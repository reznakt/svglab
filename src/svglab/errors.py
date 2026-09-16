"""Business logic exceptions for the svglab package."""

from typing_extensions import override


class SvgError(Exception):
    """Base class for exceptions in this package."""


class SvgElementNotFoundError(SvgError):
    """Exception raised by methods that search the element tree."""


class SvgPathError(SvgError):
    """Exception raised by methods that manipulate paths."""


class SvgPathMissingMoveToError(SvgPathError):
    """Exception raised when a path does not start with a MoveTo command."""

    @override
    def __init__(self) -> None:
        super().__init__("Path must start with a MoveTo command")


class SvgUnitConversionError(SvgError):
    """Exception raised when a unit conversion fails."""

    @override
    def __init__(
        self, *, original_unit: object, target_unit: object
    ) -> None:
        super().__init__(
            f"Unable to convert {original_unit!r} to {target_unit!r}"
        )


class SvgRenderError(SvgError):
    """Exception raised when a document cannot be rendered into an image."""


class SvgInvalidAttributeWarning(UserWarning):
    """Warning emitted when `parse_svg` drops an attribute it cannot parse."""


class SvgTransformSwapError(SvgError):
    """Exception raised when two transformations cannot be swapped."""

    @override
    def __init__(self, transform_a: object, transform_b: object) -> None:
        super().__init__(
            f"Cannot swap {transform_a!r} and {transform_b!r}"
        )


class SvgTransformOriginError(SvgError):
    """Exception raised when a transform origin value is unsupported."""

    @override
    def __init__(self, transform_origin: object) -> None:
        super().__init__(
            f"Unsupported transform-origin: {transform_origin!r}"
        )


class SvgSingularMatrixError(SvgError):
    """Exception raised when a singular matrix cannot be worked with."""

    @override
    def __init__(self, matrix: object) -> None:
        super().__init__(f"Matrix {matrix!r} is singular")
