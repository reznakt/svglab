"""Definition of the SVG `<path-data>` type.

Use `PathData` to represent path data in SVG. Use `PathDataType` in Pydantic
fields.
"""

from __future__ import annotations

import abc
import contextlib
from collections.abc import Generator, Iterable, Iterator, MutableSequence

import lark
import pydantic_core
from typing_extensions import (
    Annotated,
    Final,
    Literal,
    Protocol,
    Self,
    SupportsIndex,
    TypeAlias,
    final,
    overload,
    override,
    runtime_checkable,
)

from svglab.attrparse.parse import (
    FiniteFloat,
    get_validator,
    inline_args,
    parse,
)
from svglab.attrparse.point import Point
from svglab.attrparse.transform import (
    Matrix,
    PointAddSubWithTranslateRMatmul,
    Rotate,
    Scale,
    SkewX,
    SkewY,
    TransformFunction,
    Translate,
)
from svglab.errors import SvgPathMissingMoveToError
from svglab.mixins import CustomModel
from svglab.models import DATACLASS_CONFIG, dataclass
from svglab.protocols import CustomSerializable, SupportsFloatOrIndex
from svglab.serialize import (
    get_current_formatter,
    serialize_path_command,
    serialize_point,
)
from svglab.utils.iterutils import is_first_index, pairwise
from svglab.utils.mathutils import cos, is_close, sin
from svglab.utils.miscutils import basic_compare


_Flag: TypeAlias = Literal["0", "1"]


@dataclass(config=DATACLASS_CONFIG)
class _PathCommandBase:
    pass


@runtime_checkable
class _HasEnd(Protocol):
    end: Point


class _PhysicalPathCommand(
    _PathCommandBase,
    PointAddSubWithTranslateRMatmul,
    metaclass=abc.ABCMeta,
):
    pass


@final
@dataclass(config=DATACLASS_CONFIG)
class ClosePath(_PathCommandBase):
    """Close the current subpath (Z).

    The subpath is closed by drawing a straight line from the current
    point to the current subpath's initial point.

    """


@final
@dataclass(config=DATACLASS_CONFIG)
class LineTo(_HasEnd, _PhysicalPathCommand):
    """Draw a line from the current point to the given end point (L)."""

    end: Point

    @override
    def __rmatmul__(self, other: TransformFunction) -> Self:
        return type(self)(end=other @ self.end)


@final
@dataclass(config=DATACLASS_CONFIG)
class HorizontalLineTo(_PhysicalPathCommand):
    """Draw a horizontal line from the current point (H)."""

    x: float

    def to_line(self) -> LineTo:
        """Convert to a `LineTo` instance."""
        return LineTo(end=Point(self.x, 0))

    @overload
    def __rmatmul__(self, other: Translate | Scale) -> Self: ...

    @overload
    def __rmatmul__(
        self, other: Rotate | SkewX | SkewY | Matrix
    ) -> LineTo: ...

    @override
    def __rmatmul__(self, other: TransformFunction) -> Self | LineTo:
        if isinstance(other, Translate | Scale):
            x, _ = other @ Point(self.x, 0)

            return type(self)(x=x)

        return other @ self.to_line()


@final
@dataclass(config=DATACLASS_CONFIG)
class VerticalLineTo(_PhysicalPathCommand):
    """Draw a vertical line from the current point (V)."""

    y: float

    def to_line(self) -> LineTo:
        """Convert to a `LineTo` instance."""
        return LineTo(end=Point(0, self.y))

    @overload
    def __rmatmul__(self, other: Translate | Scale) -> Self: ...

    @overload
    def __rmatmul__(
        self, other: Rotate | SkewX | SkewY | Matrix
    ) -> LineTo: ...

    @override
    def __rmatmul__(self, other: TransformFunction) -> Self | LineTo:
        if isinstance(other, Translate | Scale):
            _, y = other @ Point(0, self.y)

            return type(self)(y=y)

        return other @ self.to_line()


@final
@dataclass(config=DATACLASS_CONFIG)
class SmoothQuadraticBezierTo(_HasEnd, _PhysicalPathCommand):
    """Draw a smooth/shorthand quadratic Bézier curve (T).

    The curve is drawn from the current point to the end point. The control
    point is calculated based on the previous command as a reflection of the
    previous control point across the end point of the previous command. If
    the previous command is not a `Q` or `T`, the control point is the current
    point.
    """

    end: Point

    @override
    def __rmatmul__(self, other: TransformFunction) -> Self:
        return type(self)(end=other @ self.end)


@final
@dataclass(config=DATACLASS_CONFIG)
class SmoothCubicBezierTo(_HasEnd, _PhysicalPathCommand):
    """Draw a smooth/shorthand cubic Bézier curve (S).

    The curve is drawn from the current point to the end point. The first
    control point is calculated based on the previous command as a reflection
    of the second control point of the previous command across the end point
    of the previous command. If the previous command is not a `C` or `S`, the
    first control point is the current point. The second control point is
    given as an argument.
    """

    control2: Point
    end: Point

    @override
    def __rmatmul__(self, other: TransformFunction) -> Self:
        return type(self)(
            control2=other @ self.control2, end=other @ self.end
        )


@final
@dataclass(config=DATACLASS_CONFIG)
class MoveTo(_HasEnd, _PhysicalPathCommand):
    """Move the current point to the end point and start a new subpath (M)."""

    end: Point

    @override
    def __rmatmul__(self, other: TransformFunction) -> Self:
        return type(self)(end=other @ self.end)


@final
@dataclass(config=DATACLASS_CONFIG)
class QuadraticBezierTo(_HasEnd, _PhysicalPathCommand):
    """Draw a quadratic Bézier curve (Q).

    The curve is drawn from the current point to the end point using `control`
    as the control point.
    """

    control: Point
    end: Point

    @override
    def __rmatmul__(self, other: TransformFunction) -> Self:
        return type(self)(
            control=other @ self.control, end=other @ self.end
        )


@final
@dataclass(config=DATACLASS_CONFIG)
class CubicBezierTo(_HasEnd, _PhysicalPathCommand):
    """Draw a cubic Bézier curve (C).

    The curve is drawn from the current point to the end point using
    `control1` and `control2` as the control points.
    """

    control1: Point
    control2: Point
    end: Point

    @override
    def __rmatmul__(self, other: TransformFunction) -> Self:
        return type(self)(
            control1=other @ self.control1,
            control2=other @ self.control2,
            end=other @ self.end,
        )


@final
@dataclass(config=DATACLASS_CONFIG)
class ArcTo(_HasEnd, _PhysicalPathCommand):
    """Draw an elliptical arc (A).

    The arc is drawn from the current point to the end point using the
    following parameters:

    - `radii`: The radii of the arc.
    - `angle`: The x-axis rotation angle in degrees.
    - `large`: A flag indicating whether the arc is large or small.
    - `sweep`: A flag indicating whether the arc is drawn in a positive or
    negative angle direction.
    """

    radii: Point
    angle: float
    large: bool
    sweep: bool
    end: Point

    @override
    def __rmatmul__(self, other: TransformFunction) -> Self:
        radii = self.radii
        angle = self.angle
        sweep = self.sweep
        end = self.end

        match other:
            case Translate():
                end = other @ end
            case Scale(sx, sy):
                # a tilted ellipse changes shape, not just size, so the new
                # radii and rotation cannot be expressed in terms of the old
                if not is_close(abs(sx), abs(sy)) and not is_close(
                    sin(2 * angle), 0
                ):
                    msg = (
                        "Unable to scale a tilted arc by differing"
                        f" factors: {other}"
                    )
                    raise NotImplementedError(msg)

                # a quarter turn swaps the axes of the ellipse, and with
                # them the factors that apply to each radius
                scaled_radii = (
                    Point(radii.x * sy, radii.y * sx)
                    if is_close(cos(angle), 0)
                    else other @ radii
                )
                radii = Point(abs(scaled_radii.x), abs(scaled_radii.y))
                end = other @ end

                # a mirroring scale flips the ellipse over
                if sx * sy < 0:
                    angle = -angle
                    sweep = not sweep
            case Rotate(a):
                angle += a
                end = other @ end
            case _:
                msg = f"Unsupported transform: {other}"
                raise NotImplementedError(msg)

        return type(self)(
            radii=radii,
            angle=angle,
            large=self.large,
            sweep=sweep,
            end=end,
        )


PathCommand: TypeAlias = (
    ArcTo
    | ClosePath
    | CubicBezierTo
    | HorizontalLineTo
    | LineTo
    | MoveTo
    | QuadraticBezierTo
    | SmoothCubicBezierTo
    | SmoothQuadraticBezierTo
    | VerticalLineTo
)


def _get_latest_moveto(path_data: PathData, max_idx: int) -> MoveTo:
    for i in range(max_idx, -1, -1):
        cmd = path_data[i]

        if isinstance(cmd, MoveTo):
            return cmd

    msg = f"MoveTo command not found ({max_idx=})"
    raise ValueError(msg)


def _get_end_at(path_data: PathData, idx: int) -> Point:
    """Get the end point of the path command at the given index.

    For commands that have a set end point, this function returns the end
    point. For commands that do not have a set end point, this function
    calculates the end point based on command-specific logic.

    Args:
        path_data: The path containing the command.
        idx: The index of the command to get the end point of.

    Returns:
        The end point of the command.

    Raises:
        IndexError: If the index is out of range, or if resolving the
            coordinates would require looking before the start of the path.

    Examples:
        >>> path_data = PathData.from_str("M 10,10 H 100 V 100 Z")
        >>> _get_end_at(path_data, 0)
        Point(x=10.0, y=10.0)
        >>> _get_end_at(path_data, 1)
        Point(x=100.0, y=10.0)
        >>> _get_end_at(path_data, 2)
        Point(x=100.0, y=100.0)
        >>> _get_end_at(path_data, 3)
        Point(x=10.0, y=10.0)
        >>> _get_end_at(path_data, 4)
        Traceback (most recent call last):
            ...
        IndexError: list index out of range

    """
    # shorthand line commands set one coordinate and inherit the other, so
    # walk backwards until both are known
    x: float | None = None
    y: float | None = None

    while x is None or y is None:
        # a negative index would wrap around to the end of the path
        if idx < 0:
            msg = f"Path command index out of range ({idx=})"
            raise IndexError(msg)

        end: Point | None = None

        match path_data[idx]:
            case HorizontalLineTo(x=command_x):
                x = command_x if x is None else x
            case VerticalLineTo(y=command_y):
                y = command_y if y is None else y
            case ClosePath():
                end = _get_latest_moveto(path_data, idx).end
            case command:
                end = command.end

        if end is not None:
            x = end.x if x is None else x
            y = end.y if y is None else y

        idx -= 1

    return Point(x, y)


def _iter_end_points(path_data: PathData, /) -> Generator[Point]:
    """Iterate over the end points of all commands in a path.

    This is equivalent to calling `_get_end_at()` for every index, but folds
    the current point forward, which makes walking the whole path linear
    rather than quadratic.

    Args:
        path_data: The path to iterate over.

    Yields:
        The end point of each command, in order.

    Examples:
        >>> path_data = PathData.from_str("M 10,10 H 100 V 100 Z")
        >>> [tuple(end) for end in _iter_end_points(path_data)]
        [(10.0, 10.0), (100.0, 10.0), (100.0, 100.0), (10.0, 10.0)]

    """
    end = subpath_start = Point.zero()

    for command in path_data:
        match command:
            case MoveTo(end=command_end):
                end = subpath_start = command_end
            case ClosePath():
                end = subpath_start
            case HorizontalLineTo(x=x):
                end = Point(x, end.y)
            case VerticalLineTo(y=y):
                end = Point(end.x, y)
            case _:
                end = command.end

        yield end


def _quadratic_control_at(  # pyright: ignore[reportUnusedFunction]
    path_data: PathData, idx: int
) -> Point:
    """Compute the control point for a smooth quadratic Bézier command (`T`).

    The control point is calculated based on the previous command. If the
    previous command is a quadratic Bézier command (`Q` or `T`), the control
    point is the reflection of the previous control point across the end
    point of the previous command. If the previous command is of any other
    type, the control point is coincident with the end point of the previous
    command.

    Args:
        path_data: The path containing the command.
        idx: The index of the smooth quadratic Bézier command.

    Returns:
        The control point for the command.

    Raises:
        ValueError: If the command has no predecessor.

    Examples:
        >>> path_data = PathData.from_str(
        ...     "M 0,0 Q 20,0 20,20 T 40,40 T 60,60"
        ... )
        >>> _quadratic_control_at(path_data, 2)
        Point(x=20.0, y=40.0)

        A `T` command following another `T` command reflects the control
        point that the previous command computed:

        >>> _quadratic_control_at(path_data, 3)
        Point(x=60.0, y=40.0)

        After any other command, the control point is the current point:

        >>> path_data = PathData.from_str("M 0,0 L 20,20 T 40,40")
        >>> _quadratic_control_at(path_data, 2)
        Point(x=20.0, y=20.0)
        >>> _quadratic_control_at(path_data, 0)
        Traceback (most recent call last):
            ...
        ValueError: Item MoveTo(end=Point(x=0.0, y=0.0)) has no predecessor.

    """
    if idx == 0:
        msg = f"Item {path_data[idx]!r} has no predecessor."
        raise ValueError(msg)

    first = idx

    while first > 0 and isinstance(
        path_data[first - 1], SmoothQuadraticBezierTo
    ):
        first -= 1

    if first == 0 and isinstance(path_data[0], SmoothQuadraticBezierTo):
        msg = f"Item {path_data[0]!r} has no predecessor."
        raise ValueError(msg)

    ends: list[Point] = []

    for end in _iter_end_points(path_data):
        ends.append(end)

        if len(ends) == idx:
            break

    prev = path_data[first - 1]

    if isinstance(prev, QuadraticBezierTo):
        control = prev.control.line_reflect(ends[first - 1])
    else:
        control = ends[first - 1]

    for k in range(first + 1, idx + 1):
        control = control.line_reflect(ends[k - 1])

    return control


def _cubic_control_at(  # pyright: ignore[reportUnusedFunction]
    path_data: PathData, idx: int
) -> Point:
    """Compute the first control point for a smooth cubic Bézier command (`S`).

    The control point is calculated based on the previous command. If the
    previous command is a cubic Bézier command (`C` or `S`), the control point
    is the reflection of the second control point of the previous command
    across the end point of the previous command. If the previous command is
    of any other type, the control point is coincident with the end point of
    the previous command.

    Args:
        path_data: The path containing the command.
        idx: The index of the smooth cubic Bézier command.

    Returns:
        The first control point for the command.

    Raises:
        ValueError: If the command has no predecessor.

    Examples:
        >>> path_data = PathData.from_str(
        ...     "M 0,0 C 20,0 20,20 40,40 S 100,100 50,50"
        ... )
        >>> _cubic_control_at(path_data, 2)
        Point(x=60.0, y=60.0)

        An `S` command following another `S` command reflects that command's
        second control point, just like after a `C` command:

        >>> path_data = PathData.from_str(
        ...     "M 0,0 C 20,0 20,20 40,40 S 100,100 50,50 S 0,0 10,10"
        ... )
        >>> _cubic_control_at(path_data, 3)
        Point(x=0.0, y=0.0)

        After any other command, the control point is the current point:

        >>> path_data = PathData.from_str("M 0,0 L 20,20 S 40,40 50,50")
        >>> _cubic_control_at(path_data, 2)
        Point(x=20.0, y=20.0)
        >>> _cubic_control_at(path_data, 0)
        Traceback (most recent call last):
            ...
        ValueError: Item MoveTo(end=Point(x=0.0, y=0.0)) has no predecessor.

    """
    if idx == 0:
        msg = f"Item {path_data[idx]!r} has no predecessor."
        raise ValueError(msg)

    prev = path_data[idx - 1]
    end = _get_end_at(path_data, idx - 1)

    if isinstance(prev, CubicBezierTo | SmoothCubicBezierTo):
        return prev.control2.line_reflect(end)

    return end


def _relativize(path_data: PathData) -> PathData:
    """Recompute the coordinates of path commands as if they were relative.

    This function takes a path and recomputes the coordinates of the path
    commands as if they were relative. This is done by subtracting the
    current position from the coordinates of each command. The resulting path
    may be used for serialization with relative coordinates.

    Args:
        path_data: The path to relativize.

    Returns:
        A new `PathData` instance with the coordinates of the path commands
        recomputed as if they were relative.

    Examples:
        >>> path_data = PathData.from_str("M 10,10 L 20,30 H 25")
        >>> _relativize(path_data)
        PathData(MoveTo(end=Point(x=10.0, y=10.0)),
                 LineTo(end=Point(x=10.0, y=20.0)),
                 HorizontalLineTo(x=5.0))

        A `ClosePath` command moves the current point back to the start of
        the subpath, so the next command is relative to that point:

        >>> path_data = PathData.from_str("M 10,10 L 20,30 Z M 15,15")
        >>> _relativize(path_data)[-1]
        MoveTo(end=Point(x=5.0, y=5.0))

    """
    result = PathData()
    pos = Point.zero()

    for command, end in zip(
        path_data, _iter_end_points(path_data), strict=True
    ):
        if isinstance(command, _PhysicalPathCommand):
            result.append(command - pos)
        else:
            result.append(command)

        pos = end

    return result


def _can_use_implicit_command(
    current: PathCommand, /, *, prev: PathCommand | None
) -> bool:
    """Determine whether a command can be serialized implicitly.

    A command can be serialized implicitly if the previous command is of the
    same type as the current command, or if the previous command is a `MoveTo`
    command and the current command is a `LineTo` command.

    Commands following a `MoveTo` command are an exception: a coordinate pair
    following a moveto is interpreted as an implicit lineto, so a `MoveTo`
    command that follows another `MoveTo` command must always be explicit.

    A `ClosePath` command has no arguments, so its letter is all there is to
    write and it is always explicit.

    Args:
        prev: The previous command.
        current: The current command.

    Returns:
        `True` if the command can be serialized implicitly, `False` otherwise.

    Examples:
        >>> _can_use_implicit_command(MoveTo(Point(10, 10)), prev=None)
        False
        >>> _can_use_implicit_command(
        ...     LineTo(Point(100, 100)), prev=MoveTo(Point(10, 10))
        ... )
        True
        >>> _can_use_implicit_command(
        ...     LineTo(Point(100, 100)), prev=LineTo(Point(10, 10))
        ... )
        True
        >>> _can_use_implicit_command(
        ...     MoveTo(Point(100, 100)), prev=MoveTo(Point(10, 10))
        ... )
        False
        >>> _can_use_implicit_command(
        ...     HorizontalLineTo(100), prev=MoveTo(Point(10, 10))
        ... )
        False
        >>> _can_use_implicit_command(
        ...     HorizontalLineTo(100), prev=LineTo(Point(10, 10))
        ... )
        False
        >>> _can_use_implicit_command(ClosePath(), prev=ClosePath())
        False

    """
    if isinstance(current, ClosePath):
        return False

    if isinstance(prev, MoveTo):
        return isinstance(current, LineTo)

    return type(prev) is type(current)


def _add_command(
    path_data: PathData, command: PathCommand, *, relative: bool = False
) -> None:
    if relative and isinstance(command, _PhysicalPathCommand):
        # if there is no previous command, just do nothing
        with contextlib.suppress(IndexError):
            command += _get_end_at(path_data, len(path_data) - 1)

    path_data.append(command)


@final
class PathData(  # ruff: ignore[PLW1641]
    MutableSequence[PathCommand],
    CustomModel,
    PointAddSubWithTranslateRMatmul,
    CustomSerializable,
):
    """A class representing the `d` attribute of a path element.

    The `d` attribute is used to define a path in SVG. This class provides
    methods for building a path by adding commands. `PathData` is also
    a `MutableSequence` of `PathCommand` instances.

    A non-empty path always starts with a `MoveTo` command. A change that
    would make it start with any other command raises
    `SvgPathMissingMoveToError`.

    Args:
        iterable: An iterable of `PathCommand` instances (for example,
            another `PathData` instance).
        start: The starting point of the path. If `start` is not `None`, a
            `MoveTo` command is automatically added to the path, moving the
            "pen" to the starting point.

    Examples:
        >>> path_data = (
        ...     PathData()
        ...     .move_to(Point(10, 10))
        ...     .line_to(Point(100, 100), relative=True)
        ... )
        >>> len(path_data)
        2
        >>> bool(path_data)
        True
        >>> path_data[0]
        MoveTo(end=Point(x=10.0, y=10.0))
        >>> path_data.pop()
        LineTo(end=Point(x=110.0, y=110.0))
        >>> path_data.close()
        PathData(MoveTo(end=Point(x=10.0, y=10.0)), ClosePath())
        >>> PathData().line_to(Point(10, 10))
        Traceback (most recent call last):
            ...
        svglab.errors.SvgPathMissingMoveToError: Path must start with ...

    """

    def __add(
        self, command: PathCommand, /, *, relative: bool = False
    ) -> Self:
        _add_command(self, command, relative=relative)

        return self

    def __init__(
        self,
        iterable: Iterable[PathCommand] = (),
        /,
        *,
        start: Point | None = None,
    ) -> None:
        """Initialize a new `PathData` instance.

        Args:
            iterable: An iterable of `PathCommand` instances (for example,
                another `PathData` instance).
            start: The starting point of the path. If `start` is not `None`, a
                `MoveTo` command is automatically added to the path, moving the
                "pen" to the starting point.

        """
        self.__commands: Final[list[PathCommand]] = []

        if start is not None:
            self.move_to(start)

        for command in iterable:
            self.__add(command)

    @override
    def insert(self, index: SupportsIndex, value: PathCommand) -> None:
        if is_first_index(self, index) and not isinstance(value, MoveTo):
            raise SvgPathMissingMoveToError

        self.__commands.insert(index, value)

    def move_to(self, end: Point, /, *, relative: bool = False) -> Self:
        """Move the current point to the end point and start a new subpath (M).

        Args:
            end: The end point of the move command.
            relative: Whether the coordinates are relative to the current
                point.

        Returns:
            A reference to the current `PathData` instance.

        """
        return self.__add(MoveTo(end=end), relative=relative)

    def line_to(self, end: Point, /, *, relative: bool = False) -> Self:
        """Draw a line from the current point to the end point (L).

        Args:
            end: The end point of the line command.
            relative: Whether the coordinates are relative to the current
                point.

        Returns:
            A reference to the current `PathData` instance.

        """
        return self.__add(LineTo(end=end), relative=relative)

    def horizontal_line_to(
        self, x: SupportsFloatOrIndex, /, *, relative: bool = False
    ) -> Self:
        """Draw a horizontal line from the current point (H).

        Args:
            x: The x-coordinate of the end point of the line command.
            relative: Whether the coordinates are relative to the current
                point.

        Returns:
            A reference to the current `PathData` instance.

        """
        return self.__add(HorizontalLineTo(x=float(x)), relative=relative)

    def vertical_line_to(
        self, y: SupportsFloatOrIndex, /, *, relative: bool = False
    ) -> Self:
        """Draw a vertical line from the current point (V).

        Args:
            y: The y-coordinate of the end point of the line command.
            relative: Whether the coordinates are relative to the current
                point.

        Returns:
            A reference to the current `PathData` instance.

        """
        return self.__add(VerticalLineTo(y=float(y)), relative=relative)

    def quadratic_bezier_to(
        self, control: Point, end: Point, /, *, relative: bool = False
    ) -> Self:
        """Draw a quadratic Bézier curve (Q).

        The curve is drawn from the current point to the end point using
        `control` as the control point.

        Args:
            control: The control point of the curve.
            end: The end point of the curve.
            relative: Whether the coordinates are relative to the current
                point.

        Returns:
            A reference to the current `PathData` instance.

        """
        return self.__add(
            QuadraticBezierTo(control=control, end=end), relative=relative
        )

    def cubic_bezier_to(
        self,
        control1: Point,
        control2: Point,
        end: Point,
        *,
        relative: bool = False,
    ) -> Self:
        """Draw a cubic Bézier curve (C).

        The curve is drawn from the current point to the end point using
        `control1` and `control2` as the control points.

        Args:
            control1: The first control point of the curve.
            control2: The second control point of the curve.
            end: The end point of the curve.
            relative: Whether the coordinates are relative to the current
                point.

        Returns:
            A reference to the current `PathData` instance.

        """
        return self.__add(
            CubicBezierTo(control1=control1, control2=control2, end=end),
            relative=relative,
        )

    def arc_to(
        self,
        radii: Point,
        angle: float,
        end: Point,
        *,
        large: bool,
        sweep: bool,
        relative: bool = False,
    ) -> Self:
        """Draw an elliptical arc (A).

        The arc is drawn from the current point to the end point.

        Args:
            radii: The radii of the arc.
            angle: The x-axis rotation angle in degrees.
            end: The end point of the arc.
            large: A flag indicating whether the arc is large or small.
            sweep: A flag indicating whether the arc is drawn in a positive or
                negative angle direction.
            relative: Whether the coordinates are relative to the current
                point.

        Returns:
            A reference to the current `PathData` instance.

        """
        return self.__add(
            ArcTo(
                radii=radii, angle=angle, large=large, sweep=sweep, end=end
            ),
            relative=relative,
        )

    def smooth_quadratic_bezier_to(
        self, end: Point, /, *, relative: bool = False
    ) -> Self:
        """Draw a smooth/shorthand quadratic Bézier curve (T).

        The curve is drawn from the current point to the end point. The
        control point is calculated based on the previous command as a
        reflection of the previous control point across the end point of the
        previous command. If the previous command is not a `Q` or `T`, the
        control point is the current point.

        Args:
            end: The end point of the curve.
            relative: Whether the coordinates are relative to the current
                point.

        Returns:
            A reference to the current `PathData` instance.

        """
        return self.__add(
            SmoothQuadraticBezierTo(end=end), relative=relative
        )

    def smooth_cubic_bezier_to(
        self, control2: Point, end: Point, /, *, relative: bool = False
    ) -> Self:
        """Draw a smooth/shorthand cubic Bézier curve (S).

        The curve is drawn from the current point to the end point. The first
        control point is calculated based on the previous command as a
        reflection of the second control point of the previous command across
        the end point of the previous command. If the previous command is not
        a `C` or `S`, the first control point is the current point. The second
        control point is given as an argument.

        Args:
            control2: The second control point of the curve.
            end: The end point of the curve.
            relative: Whether the coordinates are relative to the current
                point.

        Returns:
            A reference to the current `PathData` instance.

        """
        return self.__add(
            SmoothCubicBezierTo(control2=control2, end=end),
            relative=relative,
        )

    def close(self) -> Self:
        """Close the current subpath (Z).

        The subpath is closed by drawing a straight line from the current
        point to the current subpath's initial point.

        Returns:
            A reference to the current `PathData` instance.

        """
        return self.__add(ClosePath())

    @classmethod
    def from_str(cls, text: str) -> Self:
        """Parse a string into a `PathData` instance.

        Args:
            text: The string to parse.

        Returns:
            A new `PathData` instance created from the parsed string.

        Raises:
            ValueError: If the string cannot be parsed into a valid `PathData`
                instance.

        Examples:
            >>> path_data = PathData.from_str("M 10,10 Z")
            >>> path_data
            PathData(MoveTo(end=Point(x=10.0, y=10.0)), ClosePath())

            Relative commands are converted to absolute ones, and coordinate
            pairs following a moveto are implicit linetos:

            >>> PathData.from_str("m 10,10 20,20 h 5")
            PathData(MoveTo(end=Point(x=10.0, y=10.0)),
                     LineTo(end=Point(x=30.0, y=30.0)),
                     HorizontalLineTo(x=35.0))
            >>> PathData.from_str("")
            PathData()
            >>> PathData.from_str("L 10,10")
            Traceback (most recent call last):
                ...
            ValueError: Failed to parse text with grammar 'path_data.lark'...

        """
        path_data = parse(
            text, grammar="path_data.lark", transformer=_Transformer()
        )

        assert isinstance(path_data, cls), (
            f"Expected {cls}, got {type(path_data)}"
        )
        return path_data

    @classmethod
    @override
    def _validate(
        cls, value: object, info: pydantic_core.core_schema.ValidationInfo
    ) -> PathData:
        del info

        match value:
            case str():
                return cls.from_str(value)
            case PathData():
                return value
            case _:
                msg = f"Expected str or {cls.__name__}, got {type(value)}"
                raise ValueError(msg)

    def __apply_shorthand_formatting(self) -> PathData:
        """Apply shorthand formatting based on the formatter settings."""
        formatter = get_current_formatter()
        line = formatter.path_data_shorthand_line_commands
        curve = formatter.path_data_shorthand_curve_commands

        path_data = self

        if "never" in {line, curve}:
            path_data = path_data.resolve_shorthands(
                lines=line == "never", curves=curve == "never"
            )

        if "always" in {line, curve}:
            path_data = path_data.apply_shorthands(
                lines=line == "always", curves=curve == "always"
            )

        return path_data

    def __serialize_commands(self) -> Generator[str]:
        formatter = get_current_formatter()
        path_data = self.__apply_shorthand_formatting()

        if formatter.path_data_coordinates == "relative":
            path_data = _relativize(path_data)

        separator = (
            formatter.path_data_point_separator
            or formatter.point_separator
        )

        def pt(value: Point) -> str:
            return serialize_point(value, separator=separator)

        for prev, command in pairwise(path_data):
            implicit = (
                formatter.path_data_commands == "implicit"
                and _can_use_implicit_command(command, prev=prev)
            )

            match command:
                case MoveTo(end):
                    yield serialize_path_command(
                        pt(end), char="M", implicit=implicit
                    )
                case LineTo(end):
                    yield serialize_path_command(
                        pt(end), char="L", implicit=implicit
                    )
                case HorizontalLineTo(x):
                    yield serialize_path_command(
                        x, char="H", implicit=implicit
                    )
                case VerticalLineTo(y):
                    yield serialize_path_command(
                        y, char="V", implicit=implicit
                    )
                case QuadraticBezierTo(control, end):
                    yield serialize_path_command(
                        pt(control), pt(end), char="Q", implicit=implicit
                    )
                case SmoothQuadraticBezierTo(end):
                    yield serialize_path_command(
                        pt(end), char="T", implicit=implicit
                    )
                case CubicBezierTo(control1, control2, end):
                    yield serialize_path_command(
                        pt(control1),
                        pt(control2),
                        pt(end),
                        char="C",
                        implicit=implicit,
                    )
                case SmoothCubicBezierTo(control2, end):
                    yield serialize_path_command(
                        pt(control2), pt(end), char="S", implicit=implicit
                    )
                case ArcTo(radii, angle, large, sweep, end):
                    yield serialize_path_command(
                        pt(radii),
                        angle,
                        large,
                        sweep,
                        pt(end),
                        char="A",
                        implicit=implicit,
                    )
                case ClosePath():
                    yield serialize_path_command(
                        char="Z", implicit=implicit
                    )

    @override
    def serialize(self) -> str:
        return " ".join(self.__serialize_commands())

    def resolve_shorthands(
        self, *, lines: bool = True, curves: bool = True
    ) -> Self:
        """Resolve shorthand commands into their full-length equivalents.

        Args:
            lines: Whether to resolve shorthand line commands (`H`, `V`) into
                the full-length equivalent (`L`).
            curves: Whether to resolve shorthand curve commands (`S`, `T`) into
                the full-length equivalent (`C`, `Q`).

        Returns:
            A new `PathData` instance with the shorthand commands
            (`H`, `V`, `S`, `T`) replaced by their full-length equivalents
            (`L`, `C`, `Q`).

        Examples:
            >>> path_data = PathData.from_str("M 0,0 H 30 V 40")
            >>> path_data.resolve_shorthands()
            PathData(MoveTo(end=Point(x=0.0, y=0.0)),
                     LineTo(end=Point(x=30.0, y=0.0)),
                     LineTo(end=Point(x=30.0, y=40.0)))

            The control point of a smooth curve is the reflection of the
            previous control point, or the current point if there is none:

            >>> path_data = PathData.from_str("M 0,0 Q 10,0 10,10 T 20,20")
            >>> path_data.resolve_shorthands()[-1]
            QuadraticBezierTo(control=Point(x=10.0, y=20.0),
                              end=Point(x=20.0, y=20.0))
            >>> path_data = PathData.from_str("M 0,0 L 10,0 S 20,10 20,0")
            >>> path_data.resolve_shorthands()[-1]
            CubicBezierTo(control1=Point(x=10.0, y=0.0),
                          control2=Point(x=20.0, y=10.0),
                          end=Point(x=20.0, y=0.0))

            Either kind of shorthand can be kept:

            >>> path_data = PathData.from_str("M 0,0 H 30 T 40,40")
            >>> path_data.resolve_shorthands(lines=False)
            PathData(MoveTo(end=Point(x=0.0, y=0.0)),
                     HorizontalLineTo(x=30.0),
                     QuadraticBezierTo(control=Point(x=30.0, y=0.0),
                                       end=Point(x=40.0, y=40.0)))

        """
        path_data = type(self)()
        prev_end = Point.zero()
        prev_quad_control: Point | None = None
        prev_cubic_control2: Point | None = None

        for command, end in zip(self, _iter_end_points(self), strict=True):
            match command:
                case SmoothQuadraticBezierTo(end=end) if curves:
                    control = (
                        prev_quad_control.line_reflect(prev_end)
                        if prev_quad_control is not None
                        else prev_end
                    )
                    path_data.quadratic_bezier_to(control, end)
                    prev_quad_control = control
                    prev_cubic_control2 = None
                case SmoothCubicBezierTo(control2=control2, end=end) if (
                    curves
                ):
                    control1 = (
                        prev_cubic_control2.line_reflect(prev_end)
                        if prev_cubic_control2 is not None
                        else prev_end
                    )
                    path_data.cubic_bezier_to(control1, control2, end)
                    prev_cubic_control2 = control2
                    prev_quad_control = None
                case HorizontalLineTo(x=x) if lines:
                    path_data.line_to(Point(x, prev_end.y))
                    prev_quad_control = None
                    prev_cubic_control2 = None
                case VerticalLineTo(y=y) if lines:
                    path_data.line_to(Point(prev_end.x, y))
                    prev_quad_control = None
                    prev_cubic_control2 = None
                case _:
                    path_data.append(command)

                    if isinstance(command, QuadraticBezierTo):
                        prev_quad_control = command.control
                        prev_cubic_control2 = None
                    elif isinstance(command, SmoothQuadraticBezierTo):
                        prev_quad_control = (
                            prev_quad_control.line_reflect(prev_end)
                            if prev_quad_control is not None
                            else prev_end
                        )
                        prev_cubic_control2 = None
                    elif isinstance(
                        command, CubicBezierTo | SmoothCubicBezierTo
                    ):
                        prev_cubic_control2 = command.control2
                        prev_quad_control = None
                    else:
                        prev_quad_control = None
                        prev_cubic_control2 = None

            prev_end = end
        return path_data

    def apply_shorthands(
        self, *, lines: bool = True, curves: bool = True
    ) -> Self:
        """Convert full-length commands into shorthand commands where possible.

        Args:
            lines: Whether to convert line commands (`L`) to shorthand
                (`H`, `V`) where possible.
            curves: Whether to convert curve commands (`Q`, `C`) to shorthand
                (`T`, `S`) where possible.

        Returns:
            A new `PathData` instance with the full-length commands
            (`L`, `C`, `Q`) replaced by their shorthand equivalents
            (`H`, `V`, `S`, `T`).

        Examples:
            >>> path_data = PathData.from_str("M 1,1 L 9,1")
            >>> path_data.apply_shorthands()
            PathData(MoveTo(end=Point(x=1.0, y=1.0)), HorizontalLineTo(x=9.0))
            >>> path_data.apply_shorthands(lines=False)
            PathData(MoveTo(end=Point(x=1.0, y=1.0)),
                     LineTo(end=Point(x=9.0, y=1.0)))
            >>> PathData.from_str("M 1,1 L 1,9").apply_shorthands()
            PathData(MoveTo(end=Point(x=1.0, y=1.0)), VerticalLineTo(y=9.0))

            A curve becomes a shorthand only if its control point is the one
            the shorthand would compute, that is, the reflection of the
            previous control point or the current point if there is none:

            >>> path_data = PathData.from_str(
            ...     "M 0,0 Q 10,0 10,10 Q 10,20 20,20 Q 0,0 5,5"
            ... )
            >>> path_data.apply_shorthands()
            PathData(MoveTo(end=Point(x=0.0, y=0.0)),
                     QuadraticBezierTo(control=Point(x=10.0, y=0.0),
                                       end=Point(x=10.0, y=10.0)),
                     SmoothQuadraticBezierTo(end=Point(x=20.0, y=20.0)),
                     QuadraticBezierTo(control=Point(x=0.0, y=0.0),
                                       end=Point(x=5.0, y=5.0)))

        """
        path_data = type(self)()
        prev_end = Point.zero()
        prev_quad_control: Point | None = None
        prev_cubic_control2: Point | None = None

        for command, end in zip(self, _iter_end_points(self), strict=True):
            match command:
                case LineTo(end=end) if lines and end.x == prev_end.x:
                    path_data.vertical_line_to(end.y)
                    prev_quad_control = None
                    prev_cubic_control2 = None
                case LineTo(end=end) if lines and end.y == prev_end.y:
                    path_data.horizontal_line_to(end.x)
                    prev_quad_control = None
                    prev_cubic_control2 = None
                case QuadraticBezierTo(control=control, end=end) if curves:
                    auto_control = (
                        prev_quad_control.line_reflect(prev_end)
                        if prev_quad_control is not None
                        else prev_end
                    )

                    # keep the shorthand only if it is compatible
                    if control == auto_control:
                        path_data.smooth_quadratic_bezier_to(end)
                    else:
                        path_data.append(command)

                    prev_quad_control = control
                    prev_cubic_control2 = None
                case CubicBezierTo(
                    control1=control1, control2=control2, end=end
                ) if curves:
                    auto_control = (
                        prev_cubic_control2.line_reflect(prev_end)
                        if prev_cubic_control2 is not None
                        else prev_end
                    )

                    if control1 == auto_control:
                        path_data.smooth_cubic_bezier_to(control2, end)
                    else:
                        path_data.append(command)

                    prev_cubic_control2 = control2
                    prev_quad_control = None
                case _:
                    path_data.append(command)

                    if isinstance(command, QuadraticBezierTo):
                        prev_quad_control = command.control
                        prev_cubic_control2 = None
                    elif isinstance(command, SmoothQuadraticBezierTo):
                        prev_quad_control = (
                            prev_quad_control.line_reflect(prev_end)
                            if prev_quad_control is not None
                            else prev_end
                        )
                        prev_cubic_control2 = None
                    elif isinstance(
                        command, CubicBezierTo | SmoothCubicBezierTo
                    ):
                        prev_cubic_control2 = command.control2
                        prev_quad_control = None
                    else:
                        prev_quad_control = None
                        prev_cubic_control2 = None

            prev_end = end
        return path_data

    @overload
    def __getitem__(self, index: SupportsIndex) -> PathCommand: ...

    @overload
    def __getitem__(self, index: slice) -> Self: ...

    @override
    def __getitem__(
        self, index: SupportsIndex | slice
    ) -> PathCommand | Self:
        if isinstance(index, slice):
            return type(self)(self.__commands[index])

        return self.__commands[index]

    @overload
    def __setitem__(
        self, index: SupportsIndex, values: PathCommand
    ) -> None: ...

    @overload
    def __setitem__(
        self, index: slice, values: Iterable[PathCommand]
    ) -> None: ...

    @override
    def __setitem__(
        self,
        index: SupportsIndex | slice,
        values: PathCommand | Iterable[PathCommand],
    ) -> None:
        if isinstance(index, slice):
            raise NotImplementedError(
                "__setitem__ with a slice is not supported"
            )

        assert isinstance(values, PathCommand)

        if is_first_index(self, index) and not isinstance(values, MoveTo):
            raise SvgPathMissingMoveToError

        self.__commands[index] = values

    @overload
    def __delitem__(self, index: SupportsIndex) -> None: ...

    @overload
    def __delitem__(self, index: slice) -> None: ...

    @override
    def __delitem__(self, index: SupportsIndex | slice) -> None:
        if isinstance(index, slice):
            raise NotImplementedError(
                "__delitem__ with a slice is not supported"
            )

        if (
            is_first_index(self, index)
            and len(self) > 1
            and not isinstance(self[int(index) + 1], MoveTo)
        ):
            raise SvgPathMissingMoveToError

        del self.__commands[index]

    @override
    def __len__(self) -> int:
        return len(self.__commands)

    @override
    def __iter__(self) -> Iterator[PathCommand]:
        return iter(self.__commands)

    @override
    def __rmatmul__(self, other: TransformFunction) -> Self:
        # a shorthand line command takes the other coordinate from the current
        # point, which only translations and scalings preserve
        path_data = (
            self
            if isinstance(other, Translate | Scale)
            else self.resolve_shorthands(lines=True, curves=False)
        )

        return type(self)(
            other @ command
            if isinstance(command, _PhysicalPathCommand)
            else command
            for command in path_data
        )

    @override
    def __iadd__(self, values: Iterable[PathCommand] | Point, /) -> Self:
        if isinstance(values, Point):
            return self + values

        return super().__iadd__(values)

    @override
    def __eq__(self, other: object) -> bool:
        if not basic_compare(other, self=self):
            return False

        return len(self) == len(other) and all(
            c1 == c2 for c1, c2 in zip(self, other, strict=True)
        )

    def __copy__(self) -> Self:
        # the default implementation would share the command list
        return type(self)(self)

    @override
    def __repr__(self) -> str:
        name = type(self).__name__
        commands = ", ".join(repr(command) for command in self)
        return f"{name}({commands})"


@inline_args
class _Transformer(lark.Transformer[lark.Token, PathData]):
    point = Point
    NUMBER = FiniteFloat

    cubic_bezier = CubicBezierTo
    horizontal_line = HorizontalLineTo
    line = LineTo
    move = MoveTo
    quadratic_bezier = QuadraticBezierTo
    smooth_cubic_bezier = SmoothCubicBezierTo
    smooth_quadratic_bezier = SmoothQuadraticBezierTo
    vertical_line = VerticalLineTo
    z = ClosePath

    def FLAG(self, value: _Flag) -> bool:  # ruff: ignore[N802]
        return value == "1"

    def arc(
        self,
        radii: Point,
        angle: float,
        large: bool,  # ruff: ignore[FBT001]
        sweep: bool,  # ruff: ignore[FBT001]
        end: Point,
    ) -> ArcTo:
        return ArcTo(
            radii=radii, angle=angle, large=large, sweep=sweep, end=end
        )

    @lark.v_args(inline=False)
    def path(
        self, args: list[PathCommand | lark.Tree[PathCommand | lark.Token]]
    ) -> PathData:
        path_data = PathData()

        for item in args:
            match item:
                # simple commands like `Z` require no further processing
                case _PathCommandBase() as command:
                    _add_command(path_data, command)
                # commands that are part of a group need to be extracted;
                # the relative flag is applied if the group is relative
                case lark.Tree(data=name, children=commands):
                    # sanity check for when the grammar changes
                    assert "relative" in name or "absolute" in name
                    relative = "relative" in name

                    for command in commands:
                        assert isinstance(command, _PathCommandBase)
                        _add_command(path_data, command, relative=relative)

        return path_data


PathDataType: TypeAlias = Annotated[
    PathData,
    get_validator(grammar="path_data.lark", transformer=_Transformer()),
]
