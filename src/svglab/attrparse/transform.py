"""Definition of the SVG `<transform-list>` type and transformation functions.

Use `Transform` to represent transform lists in SVG.
Use `TransformType` in Pydantic fields.

Use `Translate`, `Scale`, `Rotate`, `SkewX`, `SkewY`, and `Matrix` to represent
transformations. Use `TransformFunction` to represent any transformation. Use
`Reifiable` to represent transformations that can be reified.
"""

from __future__ import annotations

import abc
import functools
import itertools
import math
import operator
from collections.abc import Iterable

import lark
import numpy as np
import numpy.typing as npt
from typing_extensions import (
    Annotated,
    Self,
    TypeAlias,
    final,
    overload,
    override,
)

from svglab.attrparse.parse import (
    FiniteFloat,
    get_validator,
    inline_args,
    v_args_to_list,
)
from svglab.mixins import AddSub
from svglab.models import DATACLASS_CONFIG, dataclass
from svglab.protocols import CustomSerializable, PointLike, SupportsRMatmul
from svglab.serialize import serialize, serialize_function_call
from svglab.utils.mathutils import arctan, cos, degrees, is_close, sin, tan
from svglab.utils.miscutils import basic_compare
from svglab.utiltypes import NpFloatArray


_Vector: TypeAlias = tuple[float, float]
"""A 2D vector."""


def _dot_product(u: _Vector, v: _Vector, /) -> float:
    """Calculate the dot product of two vectors.

    Args:
        u: The first vector.
        v: The second vector.

    Returns:
        The dot product of the two vectors.

    Examples:
        >>> _dot_product((1.0, 2.0), (3.0, 4.0))
        11.0
        >>> _dot_product((1.0, 2.0), (1.0, 2.0))
        5.0
        >>> _dot_product((1.0, 2.0), (0.0, 0.0))
        0.0

    """
    u1, u2 = u
    v1, v2 = v

    return u1 * v1 + u2 * v2


class _TransformFunctionBase(CustomSerializable, metaclass=abc.ABCMeta):
    @abc.abstractmethod
    def to_matrix(self) -> Matrix:
        """Convert the transformation to a `Matrix` instance.

        Returns:
            The transformation as a matrix.

        Examples:
            >>> t = Translate(10, 20)
            >>> t.to_matrix()
            Matrix(a=1.0, b=0.0, c=0.0, d=1.0, e=10.0, f=20.0)
            >>> Matrix(1, 2, 3, 4, 5, 6).to_matrix()
            Matrix(a=1.0, b=2.0, c=3.0, d=4.0, e=5.0, f=6.0)

        """
        ...

    def __array__(
        self,
        dtype: npt.DTypeLike | None = None,
        *,
        copy: bool | None = None,
    ) -> NpFloatArray:
        if copy is False:
            raise ValueError(
                "copy=False is not supported since the array is dynamically"
                " generated."
            )

        a, b, c, d, e, f = self.to_matrix().to_tuple()

        # fmt: off
        layout = [
            [a, c, e],
            [b, d, f],
            [0, 0, 1]
        ]
        # fmt: on

        return np.array(layout, dtype=dtype, copy=copy)

    def __matmul__(self, other: _TransformFunctionBase, /) -> Matrix:
        # reachable at runtime; declaring `other: object` would make pyright
        # stop falling back to `__rmatmul__` of the right operand
        if not isinstance(  # pyright: ignore[reportUnnecessaryIsInstance]
            other, _TransformFunctionBase
        ):
            return NotImplemented

        prod = np.array(self) @ np.array(other)

        return Matrix(
            a=prod[0, 0],
            b=prod[1, 0],
            c=prod[0, 1],
            d=prod[1, 1],
            e=prod[0, 2],
            f=prod[1, 2],
        )


@dataclass(frozen=True, config=DATACLASS_CONFIG)
class _Scale(_TransformFunctionBase):
    sx: float
    sy: float

    @override
    def serialize(self) -> str:
        args = [self.sx]

        if not is_close(self.sx, self.sy):
            args.append(self.sy)

        return serialize_function_call(
            "scale", *args, precision_group="scale"
        )

    @override
    def to_matrix(self) -> Matrix:
        return Matrix(a=self.sx, b=0, c=0, d=self.sy, e=0, f=0)

    @override
    def __eq__(self, other: object, /) -> bool:
        if not basic_compare(other, self=self):
            return False

        return is_close(self.sx, other.sx) and is_close(self.sy, other.sy)

    @override
    def __hash__(self) -> int:
        return hash((type(self), self.sx, self.sy))


@final
class Scale(_Scale):
    """A transformation that scales a shape by a given factor.

    Examples:
        >>> Scale(2).to_matrix()
        Matrix(a=2.0, b=0.0, c=0.0, d=2.0, e=0.0, f=0.0)
        >>> Scale(2, 3).to_matrix()
        Matrix(a=2.0, b=0.0, c=0.0, d=3.0, e=0.0, f=0.0)
        >>> Scale(2, 0).to_matrix()
        Matrix(a=2.0, b=0.0, c=0.0, d=0.0, e=0.0, f=0.0)

    """

    @overload
    def __init__(self, sx: float, /) -> None: ...

    @overload
    def __init__(self, sx: float, sy: float, /) -> None: ...

    def __init__(self, sx: float, sy: float | None = None, /) -> None:
        """Initialize a `Scale` transformation.

        Args:
            sx: The scaling factor on the x-axis.
            sy: The scaling factor on the y-axis. If not given, is assumed to
                be equal to `sx`.

        """
        super().__init__(sx, sy if sy is not None else sx)


@dataclass(frozen=True, config=DATACLASS_CONFIG)
class _Rotate(_TransformFunctionBase):
    angle: float
    cx: float
    cy: float

    @override
    def serialize(self) -> str:
        angle = serialize(self.angle, precision_group="angle")
        origin: list[float] = []

        if not is_close(self.cx, 0) or not is_close(self.cy, 0):
            origin.extend([self.cx, self.cy])

        return serialize_function_call("rotate", angle, *origin)

    @override
    def to_matrix(self) -> Matrix:
        sin_a = sin(self.angle)
        cos_a = cos(self.angle)

        rot = Matrix(a=cos_a, b=sin_a, c=-sin_a, d=cos_a, e=0, f=0)

        if is_close(self.cx, 0) and is_close(self.cy, 0):
            return rot

        # translate to origin, rotate, translate back
        return (
            Translate(self.cx, self.cy)
            @ rot
            @ Translate(-self.cx, -self.cy)
        )

    @override
    def __eq__(self, other: object, /) -> bool:
        if not basic_compare(other, self=self):
            return False

        return (
            is_close(self.angle, other.angle)
            and is_close(self.cx, other.cx)
            and is_close(self.cy, other.cy)
        )

    @override
    def __hash__(self) -> int:
        return hash((type(self), self.angle, self.cx, self.cy))


@final
class Rotate(_Rotate):
    """A transformation that rotates a shape by a given angle."""

    @overload
    def __init__(self, angle: float, /) -> None: ...

    @overload
    def __init__(self, angle: float, /, cx: float, cy: float) -> None: ...

    def __init__(
        self, angle: float, /, cx: float = 0, cy: float = 0
    ) -> None:
        """Initialize a `Rotate` transformation.

        Args:
            angle: The angle to rotate the shape by, in degrees. The rotation
                is clockwise, as the y-axis points down.
            cx: The x-coordinate of the point to rotate around. If not given,
                is assumed to be 0.
            cy: The y-coordinate of the point to rotate around. If not given,
                is assumed to be 0.

        """
        super().__init__(angle, cx, cy)


@final
@dataclass(frozen=True, config=DATACLASS_CONFIG)
class SkewY(_TransformFunctionBase):
    """A transformation that skews a shape along the y-axis.

    The shape is skewed by `angle` degrees along the y-axis.
    """

    angle: float

    @override
    def serialize(self) -> str:
        return serialize_function_call(
            "skewY", self.angle, precision_group="angle"
        )

    @override
    def to_matrix(self) -> Matrix:
        return Matrix(a=1, b=tan(self.angle), c=0, d=1, e=0, f=0)

    @override
    def __eq__(self, other: object, /) -> bool:
        if not basic_compare(other, self=self):
            return False

        return is_close(self.angle, other.angle)

    @override
    def __hash__(self) -> int:
        return hash((type(self), self.angle))


@final
@dataclass(frozen=True, config=DATACLASS_CONFIG)
class SkewX(_TransformFunctionBase):
    """A transformation that skews a shape along the x-axis.

    The shape is skewed by `angle` degrees along the x-axis.
    """

    angle: float

    @override
    def serialize(self) -> str:
        return serialize_function_call(
            "skewX", self.angle, precision_group="angle"
        )

    @override
    def to_matrix(self) -> Matrix:
        return Matrix(a=1, b=0, c=tan(self.angle), d=1, e=0, f=0)

    @override
    def __eq__(self, other: object, /) -> bool:
        if not basic_compare(other, self=self):
            return False

        return is_close(self.angle, other.angle)

    @override
    def __hash__(self) -> int:
        return hash((type(self), self.angle))


def _transform_weight(transform: Iterable[TransformFunction], /) -> int:
    """Calculate the weight of a transformation.

    The weight is used to determine the best decomposition of a matrix.

    Args:
        transform: The transformation to calculate the weight of.

    Returns:
        The weight of the transformation - the higher the weight, the more
        complex the transformation.

    """
    weight = 0

    for t in transform:
        match t:
            case SkewX() | SkewY():
                weight += 1_000_000
            case Scale(sx, sy) if not is_close(sx, sy):
                weight += 1_000_000
            case Rotate():
                weight += 1_000
            case _:
                weight += 1

    return weight


@dataclass(frozen=True, config=DATACLASS_CONFIG)
class _Translate(_TransformFunctionBase):
    tx: float
    ty: float

    @override
    def serialize(self) -> str:
        args = [self.tx]

        if not is_close(self.ty, 0):
            args.append(self.ty)

        return serialize_function_call("translate", *args)

    @override
    def to_matrix(self) -> Matrix:
        return Matrix(a=1, b=0, c=0, d=1, e=self.tx, f=self.ty)

    @override
    def __eq__(self, other: object, /) -> bool:
        if not basic_compare(other, self=self):
            return False

        return is_close(self.tx, other.tx) and is_close(self.ty, other.ty)

    @override
    def __hash__(self) -> int:
        return hash((type(self), self.tx, self.ty))


@final
class Translate(_Translate):
    """A transformation that translates a shape by a given distance."""

    @overload
    def __init__(self, tx: float, /) -> None: ...

    @overload
    def __init__(self, tx: float, ty: float, /) -> None: ...

    def __init__(self, tx: float, ty: float = 0, /) -> None:
        """Initialize a `Translate` transformation.

        Args:
            tx: The distance to translate the shape by on the x-axis.
            ty: The distance to translate the shape by on the y-axis. If not
                given, is assumed to be equal to 0.

        """
        super().__init__(tx, ty)


def _remove_redundant_transformations(
    transform: Iterable[TransformFunction],
) -> Transform:
    result: Transform = []

    for t in transform:
        match t:
            case Translate(tx, ty) if is_close(tx, 0) and is_close(ty, 0):
                continue
            case Scale(sx, sy) if is_close(sx, 1) and is_close(sy, 1):
                continue
            case Rotate(angle) | SkewX(angle) | SkewY(angle) if is_close(
                angle, 0
            ):
                continue
            case _:
                result.append(t)

    return result


@final
@dataclass(frozen=True, config=DATACLASS_CONFIG)
class Matrix(_TransformFunctionBase):
    """An arbitrary affine transformation.

    The transformation is represented by a 3x3 matrix in homogeneous
    coordinates:
    ```
    | a c e |
    | b d f |
    | 0 0 1 |
    ```
    """

    a: float
    b: float
    c: float
    d: float
    e: float
    f: float

    @classmethod
    def identity(cls) -> Self:
        """Create an identity matrix."""
        return cls(1, 0, 0, 1, 0, 0)

    @override
    def serialize(self) -> str:
        return serialize_function_call(
            "matrix", self.a, self.b, self.c, self.d, self.e, self.f
        )

    @override
    def to_matrix(self) -> Matrix:
        return self

    def to_tuple(self) -> tuple[float, float, float, float, float, float]:
        """Convert the matrix to a tuple.

        Returns:
            The matrix as a tuple.

        Examples:
            >>> m = Matrix(1, 2, 3, 4, 5, 6)
            >>> m.to_tuple()
            (1.0, 2.0, 3.0, 4.0, 5.0, 6.0)

        """
        return self.a, self.b, self.c, self.d, self.e, self.f

    def determinant(self) -> float:
        """Calculate the determinant of the matrix.

        The determinant shows how the matrix scales the area of a shape.
        For example, a determinant of 1 means the area is unchanged.
        The determinant of 0 means the transformation is degenerate.

        Returns:
            The determinant of the matrix.

        Examples:
            >>> m = Matrix(1, 2, 3, 4, 5, 6)
            >>> m.determinant()
            -2.0

        """
        return self.a * self.d - self.b * self.c

    def __qr_decompose(self) -> Transform:
        result: Transform = []
        a, b, c, d, e, f = self.to_tuple()

        # we prefer to use r over s if possible
        if not is_close(a, 0) or not is_close(b, 0):
            result.append(Translate(e, f))

            r = math.hypot(a, b)
            # `atan2` is the closed form of the paper's sign(b) * arccos(a/r),
            # without the singularity at b == 0
            angle = degrees(math.atan2(b, a))
            result.append(Rotate(angle))

            det = self.determinant()
            result.append(Scale(r, det / r))

            col_dot = _dot_product((a, b), (c, d))
            angle = arctan(col_dot / r**2)
            result.append(SkewX(angle))

        # if r is unsuitable, we use s
        elif not is_close(c, 0) or not is_close(d, 0):
            result.append(Translate(e, f))

            s = math.hypot(c, d)
            angle = degrees(math.atan2(-c, d))
            result.append(Rotate(angle))

            det = self.determinant()
            result.append(Scale(det / s, s))

            col_dot = _dot_product((a, b), (c, d))
            angle = arctan(col_dot / s**2)
            result.append(SkewY(angle))

        # degenerate transformation; the translation must still be preserved
        else:
            result.append(Translate(e, f))
            result.append(Scale(0))

        return result

    def __ldu_decompose(self) -> Transform:
        result: Transform = []
        a, b, c, d, e, f = self.to_tuple()

        result.append(Translate(e, f))

        if not is_close(a, 0):
            result.append(SkewY(arctan(b / a)))
            result.append(Scale(a, self.determinant() / a))
            result.append(SkewX(arctan(c / a)))
        elif not is_close(b, 0):
            result.append(Rotate(90))
            result.append(Scale(b, self.determinant() / b))
            result.append(SkewX(arctan(d / b)))
        else:
            result.append(Scale(c, d))
            result.append(SkewX(45))
            result.append(Scale(0, 1))

        return result

    def decompose(self) -> Transform:
        """Decompose the matrix into elementary transformations.

        The result is a list of transformations that, when composed, are
        equivalent to the original matrix.

        The algorithm is based on Frédéric Wang's [Decomposition of
        2D-transform matrices](https://frederic-wang.fr/2013/12/01/decomposition-of-2d-transform-matrices/).

        Two decomposition methods are used: QR and LDU. The
        final decomposition is chosen based on which method produces the
        transformation with the lowest complexity.

        Returns:
            A transformation list composed of elementary transformations.

        Examples:
            >>> m = Translate(10, 20).to_matrix()
            >>> m.decompose()
            [Translate(tx=10.0, ty=20.0)]
            >>> m = SkewY(45).to_matrix()
            >>> m.decompose()
            [SkewY(angle=45.0)]
            >>> m = Translate(10, 20) @ Scale(2, 2)
            >>> m.decompose()
            [Translate(tx=10.0, ty=20.0), Scale(sx=2.0, sy=2.0)]
            >>> Rotate(30).to_matrix().decompose()
            [Rotate(angle=30.0, cx=0.0, cy=0.0)]
            >>> Scale(-1, 1).to_matrix().decompose()
            [Scale(sx=-1.0, sy=1.0)]
            >>> Matrix.identity().decompose()
            []

        """
        decompositions = [self.__ldu_decompose(), self.__qr_decompose()]

        return min(
            map(_remove_redundant_transformations, decompositions),
            key=_transform_weight,
        )

    @override
    def __eq__(self, other: object, /) -> bool:
        if not basic_compare(other, self=self):
            return False

        return all(
            itertools.starmap(
                is_close,
                zip(self.to_tuple(), other.to_tuple(), strict=True),
            )
        )

    @override
    def __hash__(self) -> int:
        return hash((type(self), self.to_tuple()))


TransformFunction: TypeAlias = (
    Translate | Scale | Rotate | SkewX | SkewY | Matrix
)
"""A function that represents a transformation."""

Transform: TypeAlias = list[TransformFunction]
"""A list of transformations."""

Reifiable: TypeAlias = Translate | Scale
"""A transformation that can be reified."""


def decompose_matrices(transform: Transform) -> None:
    """Decompose matrices in a transformation list into elementary transforms.

    See `Matrix.decompose` for more information.

    Args:
        transform: The transformation list to decompose.

    Examples:
        >>> transform = [Matrix(1, 0, 0, 1, 10, 20)]
        >>> decompose_matrices(transform)
        >>> transform
        [Translate(tx=10.0, ty=20.0)]

        A matrix may expand into several transformations or, if it is the
        identity, vanish; other transformations are left as they are:

        >>> transform = [
        ...     Scale(3),
        ...     Matrix(2, 0, 0, 2, 10, 20),
        ...     Matrix.identity(),
        ...     Rotate(5),
        ... ]
        >>> decompose_matrices(transform)
        >>> transform
        [Scale(sx=3.0, sy=3.0), Translate(tx=10.0, ty=20.0),
         Scale(sx=2.0, sy=2.0), Rotate(angle=5.0, cx=0.0, cy=0.0)]

    """
    i = 0

    while i < len(transform):
        transformation = transform[i]

        if not isinstance(transformation, Matrix):
            i += 1
            continue

        decomposition = transformation.decompose()
        transform[i : i + 1] = decomposition

        i += len(decomposition)


def compose(transforms: Iterable[TransformFunction], /) -> Matrix:
    """Compose a series of transformations into a single matrix.

    The transformations are applied in the order they are given.

    If no transformations are given, the identity matrix is returned.

    Args:
        transforms: The transformations to compose.

    Returns:
        The result of composing the transformations.

    Examples:
        >>> m1 = Matrix(1, 0, 0, 1, 2, 3)
        >>> m2 = Matrix(1, 0, 0, 1, 4, 5)
        >>> m3 = Matrix(1, 0, 0, 1, 6, 7)
        >>> compose([m1, m2, m3])
        Matrix(a=1.0, b=0.0, c=0.0, d=1.0, e=12.0, f=15.0)
        >>> compose([m1]) == m1
        True
        >>> compose([]) == Matrix.identity()
        True

        As in the `transform` attribute, each transformation acts in the
        coordinate system set up by the ones before it, so the order matters:

        >>> compose([Translate(10, 0), Scale(2)])
        Matrix(a=2.0, b=0.0, c=0.0, d=2.0, e=10.0, f=0.0)
        >>> compose([Scale(2), Translate(10, 0)])
        Matrix(a=2.0, b=0.0, c=0.0, d=2.0, e=20.0, f=0.0)

    """
    return functools.reduce(operator.matmul, transforms, Matrix.identity())


class PointAddSubWithTranslateRMatmul(
    SupportsRMatmul["Translate"], AddSub[PointLike], metaclass=abc.ABCMeta
):
    """Implement moving by a vector using multiplication with `Translate`."""

    @override
    def __add__(self, other: PointLike, /) -> Self:
        try:
            translate = Translate(other.x, other.y)
        except AttributeError:
            return NotImplemented

        return translate @ self


@inline_args
class _Transformer(lark.Transformer[lark.Token, Transform]):
    number = FiniteFloat

    translate = Translate
    scale = Scale
    rotate = Rotate
    skew_x = SkewX
    skew_y = SkewY
    matrix = Matrix

    transform_ = v_args_to_list


TransformType: TypeAlias = Annotated[
    Transform,
    get_validator(grammar="transform.lark", transformer=_Transformer()),
]
