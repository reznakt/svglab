"""Serialization of Python objects into SVG-friendly strings.

This module provides mechanisms to serialize various Python objects into
SVG-friendly strings.

The main components of this module are:

- `Formatter`: A dataclass for configuring the serialization settings.
- `serialize()`: A function that serializes a single value or multiple
  values into SVG-friendly strings.
- `get_current_formatter()` and `set_formatter()`: Functions to manage the
    current formatter.
"""

from __future__ import annotations

import contextvars
import dataclasses
import decimal
import functools
import math
from collections.abc import Iterable, Mapping, Sequence
from types import TracebackType

import pydantic
from typing_extensions import (
    TYPE_CHECKING,
    Annotated,
    Final,
    Generic,
    Literal,
    Self,
    TypeAlias,
    TypeVar,
    cast,
    final,
    overload,
    override,
)

from svglab.attrparse.iri import Iri
from svglab.attrs.names import AttributeName
from svglab.constants import FLOAT_ABSOLUTE_TOLERANCE
from svglab.elements.names import ElementName
from svglab.models import DATACLASS_CONFIG, SemicolonSeparated, dataclass
from svglab.protocols import CustomSerializable, PointLike
from svglab.utils.iterutils import pairwise
from svglab.utils.miscutils import extract_function_name_and_args
from svglab.utiltypes import LengthUnit


AlphaChannelMode: TypeAlias = Literal["percentage", "float"]

_BoolMode: TypeAlias = Literal["text", "number"]
_ColorMode: TypeAlias = Literal[
    "named", "hex-short", "hex-long", "rgb", "hsl", "auto", "original"
]
_PathDataShorthandMode: TypeAlias = Literal["always", "never", "original"]
_LengthUnitMode: TypeAlias = Literal["preserve"] | LengthUnit
_Separator: TypeAlias = Literal[", ", ",", " "]

_T = TypeVar("_T")

# pydantic validates an `Iterable` field lazily, keeping a one-shot iterator
# that cannot be pickled; collecting it into a tuple makes it reusable
_Collected: TypeAlias = Annotated[
    Iterable[_T], pydantic.AfterValidator(tuple)
]

_Precision: TypeAlias = Annotated[int, pydantic.Field(le=15)]
_PrecisionGroup: TypeAlias = Literal[
    "general", "coordinate", "opacity", "angle", "scale"
]


@dataclass(
    frozen=True, config=pydantic.ConfigDict(DATACLASS_CONFIG, strict=False)
)
class PrecisionInterval:
    """An object mapping a number interval to a precision setting."""

    start: Annotated[float, pydantic.Field(ge=0)]
    """The start (inclusive) of this interval."""

    end: Annotated[float, pydantic.Field(ge=0, allow_inf_nan=True)]
    """The end (exclusive) of this interval."""

    precision: _Precision
    """The precision to use for numbers in this interval."""

    @pydantic.model_validator(mode="after")
    def __validate_interval(self) -> Self:
        if self.end <= self.start:
            raise ValueError("End must be greater than start")

        return self


if TYPE_CHECKING:
    # A dataclass takes a descriptor's __set__ type in its constructor
    # and returns its __get__ type on read. Pydantic does the conversion.
    _Input = TypeVar("_Input")

    class _ConvertedField(Generic[_Input, _T]):
        def __init__(self, *, default: _T) -> None: ...
        def __get__(self, instance: object, owner: type) -> _T: ...
        def __set__(self, instance: object, value: _Input) -> None: ...

    _PrecisionTable: TypeAlias = _ConvertedField[
        Iterable[PrecisionInterval], tuple[PrecisionInterval, ...]
    ]
else:
    _ConvertedField = dataclasses.field

    def _validate_as(input_type: object) -> pydantic.GetPydanticSchema:
        # ValidateAs in Pydantic 2.12 also serializes as the input type.
        # Use the stored type's native serializer to honor nested filters.
        return pydantic.GetPydanticSchema(
            lambda source, handler: {
                **handler.generate_schema(input_type),
                "serialization": handler(source),
            }
        )

    _PrecisionTable: TypeAlias = Annotated[
        tuple[PrecisionInterval, ...],
        _validate_as(_Collected[PrecisionInterval]),
    ]


@dataclass(
    frozen=True,
    kw_only=True,
    config=pydantic.ConfigDict(DATACLASS_CONFIG, strict=False),
)
class FloatPrecisionSettings:
    """Settings regarding float precision.

    This class is used to define the precision settings for floating-point
    numbers in SVG serialization.

    If you don't need to define a precision table, you can just pass the
    precision to the formatter, for example `Formatter(general_precision=3)`.
    """

    precision_table: _PrecisionTable = _ConvertedField(default=())
    """
    An iterable of `PrecisionInterval` objects mapping intervals of
    floating-point numbers to their respective precision settings. The
    intervals are inclusive on the left and exclusive on the right. For
    example, it is possible to define a precision table like this:
    ```
    precision_table = {
        PrecisionInterval(0, 1, 2),
        PrecisionInterval(1, 10, 3),
    }
    ```
    This means that numbers in the interval [0, 1) will be serialized with
    a precision of 2 digits, numbers in the interval [1, 10) will be
    serialized with a precision of 3 digits. All other numbers will be
    serialized with the fallback precision. Numbers are matched by their
    absolute value, so `-0.5` falls in the interval [0, 1) as well.

    The precision table may be given as any iterable; it is stored as a tuple
    so that the settings can be reused and pickled. The order of the intervals
    does not matter. Keep in mind, however, that duplicate or overlapping
    intervals are not allowed even if a collection type that allows them is
    used (such as a list or tuple).
    """

    fallback: _Precision = math.ceil(
        math.log10(1 / FLOAT_ABSOLUTE_TOLERANCE)
    )
    """The fallback precision setting to use when the value
    does not fall within any of the specified intervals."""

    @pydantic.model_validator(mode="after")
    def __validate_precision_table(self) -> Self:
        for fst, snd in pairwise(self.__sorted_precision_table):
            if fst is not None and fst.end > snd.start:
                msg = f"Overlapping intervals: {fst} and {snd}"
                raise ValueError(msg)

        return self

    @functools.cached_property
    def __sorted_precision_table(self) -> list[PrecisionInterval]:
        return sorted(
            self.precision_table, key=lambda interval: interval.start
        )

    def get_precision(self, value: float) -> int:
        """Get the number of decimal places to use for a given number.

        Args:
            value: The number to get the precision for.

        Returns:
            The number of decimal places to use when serializing the number.

        """
        return next(
            (
                interval.precision
                for interval in self.__sorted_precision_table
                if interval.start <= abs(value) < interval.end
            ),
            self.fallback,
        )


_PrecisionInput: TypeAlias = FloatPrecisionSettings | _Precision | None

if TYPE_CHECKING:
    _PrecisionField: TypeAlias = _ConvertedField[
        _PrecisionInput, FloatPrecisionSettings | None
    ]
else:
    _PrecisionField: TypeAlias = Annotated[
        FloatPrecisionSettings | None,
        _validate_as(_PrecisionInput),
        pydantic.AfterValidator(
            lambda v: (
                FloatPrecisionSettings(fallback=v)
                if isinstance(v, int)
                else v
            )
        ),
    ]


@final
@dataclass(
    frozen=True,
    kw_only=True,
    config=pydantic.ConfigDict(DATACLASS_CONFIG, strict=False),
)
class Formatter:
    """Formatter for serializing SVG elements.

    This class, together with `set_formatter()` and `get_current_formatter()`,
    can be used to customize the serialization of SVG elements.

    The formatter can also be used as a context manager to temporarily
    change the serialization settings.
    """

    color_mode: _ColorMode = "auto"
    """
    The color serialization mode (`hsl`, `rgb`, ...) to use when serializing
    colors:

    - `named`: Serialize colors using their named representation,
                if possible. Falls back to `hex-short`.
    - `hex-short`: Serialize colors using the short hex format
                (for example, `#fff`).
    - `hex-long`: Serialize colors using the long hex format
                (for example, `#ffffff`).
    - `rgb`: Serialize colors using the RGB format
                (for example, `rgb(255, 255, 255)`).
    - `hsl`: Serialize colors using the HSL format
                (for example, `hsl(0, 0%, 100%)`).
    - `auto`: Automatically choose the most appropriate serialization mode.
    - `original`: Serialize colors using their original representation,
                if possible. Falls back to `auto`.
    """

    color_case: Literal["lower", "upper"] = "lower"
    """
    The case of the hex digits in colors serialized in a hex format (for
    example, `#FFAA00` instead of `#ffaa00`). A color kept in its original
    representation by `color_mode="original"` is written as it was given.
    """

    alpha_channel: AlphaChannelMode = "float"
    """
    The mode to use when serializing the alpha channel of colors:

    - `percentage`: Serialize the alpha channel as a percentage
                (for example, `rgba(255, 255, 255, 50%)`).
    - `float`: Serialize the alpha channel as a float
                (for example, `hsla(0, 0%, 100%, 0.5)`).
    """

    show_decimal_part_if_int: bool = False
    """
    Whether to show the decimal part of a number even if it is an integer.
    For example, `1.0` instead of `1`. Values of attributes that only accept
    integers, such as `numOctaves` or `font-weight`, never get one.
    """

    small_number_scientific_threshold: float | None = pydantic.Field(
        default=1e-6, gt=0, le=0.1
    )
    """The magnitude threshold at or below which numbers are serialized using
    scientific notation. For example, `1e-06` instead of `0.000001`. If
    `None`, scientific notation is not used for small numbers. Must be between
    0 (exclusive) and 0.1 (inclusive). Scientific notation is never used for 0.
    """

    large_number_scientific_threshold: int | None = pydantic.Field(
        default=int(1e6), gt=0
    )
    """
    The magnitude threshold at or above which numbers are serialized using
    scientific notation. For example, `1e+06` instead of `1000000`. If
    `None`, scientific notation is not used for large numbers. Must be greater
    than 0. Values of attributes that only accept integers are never written
    in scientific notation.
    """

    strip_leading_zero: bool = True
    """
    Whether to strip the leading zero from numbers between -1 and 1.
    For example, `.5` instead of `0.5`.
    """

    general_precision: _PrecisionField = _ConvertedField(
        default=FloatPrecisionSettings()
    )
    """
    The precision settings to use when serializing general numbers. This can be
    an integer that specifies the number of decimal places to use, or a
    `FloatPrecisionSettings` object. Integers are stored as settings with
    the given fallback precision.
    """

    coordinate_precision: _PrecisionField = _ConvertedField(default=None)
    """
    Settings to use when serializing coordinates. If `None`,
    `general_precision` is used. See `general_precision` for more details.
    """

    opacity_precision: _PrecisionField = _ConvertedField(default=None)
    """
    Settings to use when serializing opacity values. If `None`,
    `general_precision` is used. See `general_precision` for more details.
    """

    angle_precision: _PrecisionField = _ConvertedField(default=None)
    """
    Settings to use when serializing angles. If `None`, `general_precision`
    is used. See `general_precision` for more details.
    """

    scale_precision: _PrecisionField = _ConvertedField(default=None)
    """
    Settings to use when serializing scale values. If `None`,
    `general_precision` is used. See `general_precision` for more details.
    """

    path_data_coordinates: Literal["relative", "absolute"] = "absolute"
    """
    The coordinate mode to use when serializing path data coordinates:

    - `relative`: Serialize coordinates as relative values (e.g. use relative
                commands, for example, `l 10 10`).
    - `absolute`: Serialize coordinates as absolute values (e.g., use
                absolute commands, for example, `L 10 10`).
    """

    path_data_commands: Literal["explicit", "implicit"] = "implicit"
    """
    The command mode to use when serializing path data:

    - `implicit`: Serialize path data using implicit commands, if possible. For
                example, `M 0 0 10 10` instead of `M 0 0 L 10 10`.
    - `explicit`: Always list the commands explicitly.
    """

    path_data_shorthand_line_commands: _PathDataShorthandMode = "always"
    """
    Whether to use shorthand commands for line segments in path data:

    - `always`: Always use shorthand commands (e.g., `H` instead of `L`).
    - `never`: Never use shorthand commands.
    - `original`: Use the original commands.
    """

    path_data_shorthand_curve_commands: _PathDataShorthandMode = "always"
    """
    Whether to use shorthand commands for curve segments in path data:

    - `always`: Always use shorthand commands (e.g., `S` instead of `C`).
    - `never`: Never use shorthand commands.
    - `original`: Use the original commands.
    """

    path_data_space_before_args: bool = False
    """
    Whether to add a space before the arguments in path data commands. For
    example, `M 0 0` instead of `M0 0`.
    """

    list_separator: _Separator = " "
    """The separator to use when serializing lists of values."""

    point_separator: _Separator = ","
    """The separator to use when serializing points."""

    path_data_point_separator: _Separator | None = None
    """
    The separator to use between the coordinates of a point in path data. If
    `None`, `point_separator` is used. For example, `M 1 2 L 3 4` for paths
    while `point_separator` keeps `points="1,2 3,4"` for polygons.
    """

    indent: int = pydantic.Field(default=2, ge=0)
    """
    The number of spaces to use for indentation in the resulting SVG document.
    """

    spaces_around_attrs: bool = False
    """
    Whether to add spaces around attribute values. For example,
    `fill=" red "` instead of `fill="red"`. The values of `id`, `xml:*`
    attributes and namespace declarations are never padded.
    """

    spaces_around_function_args: bool = False
    """
    Whether to add spaces around function arguments. For example,
    `rotate( 45 )` instead of `rotate(45)`.
    """

    xmlns: Literal["always", "never", "original"] = "original"
    """
    Whether to add, remove, or keep the `xmlns` attribute in the resulting SVG
    document:

    - `always`: Always add the `xmlns` attribute.
    - `never`: Always remove the `xmlns` attribute.
    - `original`: Serialize the `xmlns` attribute as-is.
    """

    length_unit: _LengthUnitMode | _Collected[_LengthUnitMode] = "preserve"
    """
    The length unit(s) to use when serializing lengths. If set to `preserve`,
    the original unit is used. If set to a specific unit, the length is
    converted to that unit. If set to an iterable of units (stored as a
    tuple), each unit is tried in order until one succeeds. If the length
    cannot be converted to any of the specified units, the original unit is
    used.
    """

    attribute_order: Mapping[
        ElementName | Literal["*"], Sequence[AttributeName | str]
    ] = pydantic.Field(
        default_factory=dict[
            ElementName | Literal["*"], Sequence[AttributeName | str]
        ]
    )
    """
    How to order attributes in the resulting SVG document. The keys are the
    element names of the elements, and the values are lists of attribute names.
    The attributes are ordered in the order they appear in the lists. If an
    element name is `*`, the attribute order applies to all elements. If there
    is no configuration for a specific element-attribute pair, the default
    order (alphabetical) is used.
    """

    def get_precision(
        self, value: float, *, precision_group: _PrecisionGroup
    ) -> int:
        """Get the number of decimal places to use for a given number.

        The value is determined by the relevant settings in the formatter
        (`general_precision`, `coordinate_precision`, etc.), the precision
        group and the value itself.

        Args:
            value: The number to get the precision for.
            precision_group: The precision group to use when formatting
                the number.

        Returns:
            The number of decimal places to use when serializing the number.

        Raises:
            TypeError: If neither the group's nor the general precision
                is set.

        """
        settings: FloatPrecisionSettings | None = None

        for group in precision_group, "general":
            name = f"{group}_precision"

            if (
                hasattr(self, name)
                and (attr := getattr(self, name)) is not None
            ):
                settings = attr
                break

        if settings is None:
            msg = (
                "Cannot determine floating point precision for "
                f"{value=}, {precision_group=}"
            )
            raise TypeError(msg)

        return settings.get_precision(value)

    # the generated hash would fail on the `attribute_order` dict, so that
    # one field is hashed by its value instead
    @override
    def __hash__(self) -> int:
        return hash(
            tuple(
                frozenset(
                    (name, tuple(names))
                    for name, names in self.attribute_order.items()
                )
                if field.name == "attribute_order"
                else getattr(self, field.name)
                for field in dataclasses.fields(self)
            )
        )

    def __enter__(self) -> Self:
        _formatters.set((*_formatters.get(), self))
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        del exc_type, exc_val, exc_tb

        _formatters.set(_formatters.get()[:-1])


DEFAULT_FORMATTER: Final = Formatter()
"""
The default formatter used by the library. Use `set_formatter()` to set
a custom one.
"""

MINIMAL_FORMATTER: Final = Formatter(
    color_mode="original",
    indent=4,
    large_number_scientific_threshold=None,
    path_data_coordinates="absolute",
    path_data_shorthand_curve_commands="original",
    path_data_shorthand_line_commands="original",
    small_number_scientific_threshold=None,
    spaces_around_attrs=False,
    spaces_around_function_args=False,
    strip_leading_zero=False,
    xmlns="always",
)
"""Formatter aimed at compatibility and performance."""


# a stack, because `with` blocks nest; the same formatter may even be entered
# twice at once, which is what `to_xml()` does inside a `with` block.
# the innermost formatter is the current one
_formatters: Final[contextvars.ContextVar[tuple[Formatter, ...]]] = (
    contextvars.ContextVar("formatters", default=(DEFAULT_FORMATTER,))
)


def get_current_formatter() -> Formatter:
    """Obtain a reference to the current formatter."""
    return _formatters.get()[-1]


def set_formatter(formatter: Formatter, /) -> None:
    """Set the formatter for the current thread or asyncio task.

    Inside a formatter's `with` block, only that block's formatter is
    replaced, so the change is undone when the block exits.
    """
    _formatters.set((*_formatters.get()[:-1], formatter))


def _serialize_number(
    number: float, /, *, precision_group: _PrecisionGroup = "general"
) -> str:
    """Format a number into a string based on current formatter settings.

    Args:
        number: The number to format.
        precision_group: The precision group to use when formatting the number.

    Returns:
        The formatted number as a string.

    Examples:
        >>> _serialize_number(42)
        '42'
        >>> _serialize_number(3.14)
        '3.14'
        >>> _serialize_number(1.0)
        '1'
        >>> _serialize_number(1e9)
        '1e+09'
        >>> _serialize_number(-0.1)
        '-.1'
        >>> _serialize_number(0.123456789)
        '.123456789'
        >>> _serialize_number(1e-7)
        '1e-07'
        >>> _serialize_number(-1e9)
        '-1e+09'
        >>> _serialize_number(-1e-7)
        '-1e-07'
        >>> _serialize_number(0)
        '0'
        >>> _serialize_number(-0.0)
        '0'

    """
    formatter = get_current_formatter()

    number = float(number)
    number = round(
        number,
        formatter.get_precision(number, precision_group=precision_group),
    )

    abs_value = abs(number)

    use_scientific = number != 0 and (
        (
            formatter.small_number_scientific_threshold is not None
            and abs_value <= formatter.small_number_scientific_threshold
        )
        or (
            formatter.large_number_scientific_threshold is not None
            and abs_value >= formatter.large_number_scientific_threshold
        )
    )

    # repr() gives the shortest digits that read back as the same float
    value = decimal.Decimal(repr(number))
    exponent = value.adjusted() if use_scientific else 0
    mantissa = decimal.Decimal(repr(float(value.scaleb(-exponent))))

    # `f` never switches to scientific notation, `z` drops the sign of -0
    result = format(mantissa.normalize(), "zf")

    if formatter.show_decimal_part_if_int and "." not in result:
        result += ".0"

    if formatter.strip_leading_zero and result.startswith(("0.", "-0.")):
        result = result.replace("0.", ".", 1)

    if use_scientific:
        result += f"e{exponent:+03d}"

    return result


def _serialize_bool(
    value: bool,  # ruff: ignore[FBT001]
    /,
    *,
    mode: _BoolMode,
) -> str:
    """Serialize a boolean value into its SVG representation.

    Args:
        value: The boolean value to serialize.
        mode: The serialization mode to use. Can be either "text" or "number".
            If set to "text", the value is serialized as "true" or "false".
            If set to "number", the value is serialized as "1" or "0".

    Returns:
        The SVG representation of the boolean value.

    Examples:
        >>> _serialize_bool(True, mode="text")
        'true'
        >>> _serialize_bool(False, mode="text")
        'false'
        >>> _serialize_bool(True, mode="number")
        '1'
        >>> _serialize_bool(False, mode="number")
        '0'

    """
    match mode:
        case "text":
            return "true" if value else "false"
        case "number":
            return "1" if value else "0"


def _serialize(
    value: object,
    /,
    *,
    bool_mode: _BoolMode,
    precision_group: _PrecisionGroup,
) -> str:
    formatter = get_current_formatter()
    result: str

    match value:
        # `isinstance()` on a runtime-checkable Protocol is slow
        case _ if callable(getattr(value, "serialize", None)):
            result = cast(CustomSerializable, value).serialize()

            if (
                formatter.spaces_around_function_args
                and type(value) is not Iri
                and (fn_call := extract_function_name_and_args(result))
                is not None
            ):
                fn, args = fn_call
                result = f"{fn}( {args} )"
        # needs to be before int (bool is a subclass of int)
        case bool():
            result = _serialize_bool(value, mode=bool_mode)
        # only fields that accept nothing but integers hold an `int` (the
        # others coerce to `float`), and a decimal part or scientific notation
        # would make their values invalid
        case int():
            result = str(value)
        case float():
            result = _serialize_number(
                value, precision_group=precision_group
            )
        case str():
            result = value
        case bytes():
            result = value.decode()
        # this should go last to avoid classifying strings as iterables, etc.
        case Iterable():
            items: Iterable[object] = value
            separator = (
                ";"
                if isinstance(value, SemicolonSeparated)
                else formatter.list_separator
            )
            result = separator.join(
                [
                    _serialize(
                        v,
                        bool_mode=bool_mode,
                        precision_group=precision_group,
                    )
                    for v in items
                ]
            )
        case _:
            msg = f"Values of type {type(value)} are not serializable"
            raise TypeError(msg)

    return result


@overload
def serialize(
    value: object,
    /,
    *,
    bool_mode: _BoolMode = "text",
    precision_group: _PrecisionGroup = "general",
) -> str: ...


@overload
def serialize(
    first: object,
    second: object,
    /,
    *values: object,
    bool_mode: _BoolMode = "text",
    precision_group: _PrecisionGroup = "general",
) -> tuple[str, ...]: ...


def serialize(
    *values: object,
    bool_mode: _BoolMode = "text",
    precision_group: _PrecisionGroup = "general",
) -> str | tuple[str, ...]:
    """Return an SVG-friendly string representation of the given value(s)."""
    results = [
        _serialize(
            value, bool_mode=bool_mode, precision_group=precision_group
        )
        for value in values
    ]

    return results[0] if len(results) == 1 else tuple(results)


def _get_attr_precision_group(
    name: AttributeName | str,
) -> _PrecisionGroup:
    match name:
        case (
            "opacity"
            | "fill-opacity"
            | "stroke-opacity"
            | "stop-opacity"
            | "flood-opacity"
        ):
            return "opacity"
        case _:
            return "general"


def serialize_attr(name: str, value: object) -> str:
    """Serialize an attribute into its SVG representation.

    Args:
        name: The name of the attribute.
        value: The value to serialize.

    Returns:
        The SVG representation of the value.

    """
    result = serialize(
        value, precision_group=_get_attr_precision_group(name)
    )
    formatter = get_current_formatter()

    if formatter.spaces_around_attrs and not (
        name in {"id", "xmlns"} or name.startswith(("xml:", "xmlns:"))
    ):
        result = f" {result} "

    return result


def serialize_function_call(
    name: str, *args: object, precision_group: _PrecisionGroup = "general"
) -> str:
    """Serialize a function call into its SVG representation.

    Args:
        name: The name of the function.
        args: The arguments to pass to the function. If an argument is `None`,
            it is omitted.
        precision_group: The precision group to use when formatting the
            arguments.

    Returns:
        The SVG representation of the function call.

    Examples:
        >>> serialize_function_call("rotate", 45)
        'rotate(45)'
        >>> serialize_function_call("translate", 10, 20)
        'translate(10 20)'
        >>> serialize_function_call("rgb", 255, None, 0, 128)
        'rgb(255 0 128)'

    """
    args_str = serialize(
        (arg for arg in args if arg is not None),
        precision_group=precision_group,
    )

    return f"{name}({args_str})"


def serialize_point(
    point: PointLike, /, *, separator: str | None = None
) -> str:
    """Serialize a point into its SVG representation.

    Args:
        point: The point to serialize.
        separator: The separator to put between the coordinates. If `None`,
            the formatter's `point_separator` is used.

    Returns:
        The serialized point.

    Examples:
        >>> from svglab import Point
        >>> serialize_point(Point(1, 2))
        '1,2'
        >>> serialize_point(Point(1, 2), separator=" ")
        '1 2'

    """
    x, y = serialize(point.x, point.y, precision_group="coordinate")

    if separator is None:
        separator = get_current_formatter().point_separator

    return f"{x}{separator}{y}"


def serialize_path_command(
    *args: object,
    char: Literal["M", "L", "H", "V", "C", "S", "Q", "T", "A", "Z"],
    implicit: bool,
) -> str:
    """Serialize a path command.

    Args:
        args: The arguments of the command.
        char: The command character, in uppercase.
        implicit: Whether the command is implicit (i.e., the command character
            is omitted).

    Returns:
        The serialized command.

    Examples:
        >>> from svglab import Point
        >>> serialize_path_command(Point(10, 10), char="M", implicit=False)
        'M10,10'
        >>> serialize_path_command(
        ...     Point(100, 100), char="L", implicit=True
        ... )
        '100,100'
        >>> serialize_path_command(char="Z", implicit=False)
        'Z'

        Booleans, such as the flags of an arc, are serialized as numbers:

        >>> serialize_path_command(
        ...     Point(5, 5),
        ...     0,
        ...     True,
        ...     False,
        ...     Point(10, 10),
        ...     char="A",
        ...     implicit=False,
        ... )
        'A5,5 0 1 0 10,10'

    """
    formatter = get_current_formatter()
    parts: list[str] = []

    if not implicit:
        cmd = (
            char
            if formatter.path_data_coordinates == "absolute"
            else char.lower()
        )
        parts.append(cmd)

    if args:
        args_str = serialize(args, bool_mode="number")
        parts.append(args_str)

    sep = " " if formatter.path_data_space_before_args else ""

    return sep.join(parts)
