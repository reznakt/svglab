"""Definition of the SVG `<color>` type.

Use `Color` to represent colors in SVG. Use `ColorType` in Pydantic fields.
"""

import re

import pydantic_extra_types.color
from typing_extensions import TypeAlias, override

from svglab.protocols import CustomSerializable
from svglab.serialize import (
    AlphaChannelMode,
    get_current_formatter,
    serialize_function_call,
)
from svglab.utils.miscutils import extract_function_name_and_args


def _alpha_channel_as_percentage(original: str) -> str:
    """Convert the alpha channel to a percentage.

    Args:
        original: The original color string. Must be in the format
            `func(r, g, b, a)`, where `a` is a float.

    Returns:
        The color string with the alpha channel as a percentage.

    Raises:
        ValueError: If `original` is not a function call.

    Examples:
        >>> _alpha_channel_as_percentage("rgba(0, 0, 0, 0.5)")
        'rgba(0, 0, 0, 50%)'
        >>> _alpha_channel_as_percentage("hsla(0, 0%, 0%, 0.75)")
        'hsla(0, 0%, 0%, 75%)'

    """
    name_and_args = extract_function_name_and_args(original)

    if name_and_args is None:
        msg = f"Invalid color string: {original!r}"
        raise ValueError(msg)

    func, args = name_and_args

    values = args.split(", ")
    values[-1] = f"{float(values[-1]):0.0%}"

    return f"{func}({', '.join(values)})"


def _is_hex_without_hash(text: str, /) -> bool:
    """Check whether a string is a hex color without the leading `#`.

    Args:
        text: The string to check.

    Returns:
        Whether `text` is a hex color without the leading `#`.

    Examples:
        >>> _is_hex_without_hash("ff0000")
        True
        >>> _is_hex_without_hash("0xff0000")
        True
        >>> _is_hex_without_hash("#ff0000")
        False
        >>> _is_hex_without_hash("red")
        False

    """
    pattern = r"\s*(0x)?[0-9a-f]+\s*"
    return re.fullmatch(pattern, text, flags=re.IGNORECASE) is not None


class Color(pydantic_extra_types.color.Color, CustomSerializable):
    """Represents the SVG `<color>` type.

    This class is used to represent colors in SVG.
    """

    @override
    def __init__(
        self, value: pydantic_extra_types.color.ColorType
    ) -> None:
        if isinstance(value, str) and _is_hex_without_hash(value):
            msg = f"Invalid color string: {value!r}"
            raise ValueError(msg)

        super().__init__(value)

    @override
    def as_rgb(self, *, alpha_channel: AlphaChannelMode = "float") -> str:
        result = super().as_rgb()

        if self._rgba.alpha is not None and alpha_channel == "percentage":
            result = _alpha_channel_as_percentage(result)

        return result

    @override
    def as_hsl(self, *, alpha_channel: AlphaChannelMode = "float") -> str:
        result = super().as_hsl()

        if self._rgba.alpha is not None and alpha_channel == "percentage":
            result = _alpha_channel_as_percentage(result)

        return result

    @override
    def serialize(self) -> str:
        formatter = get_current_formatter()
        result: str
        verbatim = False

        match formatter.color_mode:
            case "original":
                original = self.original()

                if isinstance(original, str):
                    result = original
                    verbatim = True
                else:
                    result = self.as_named(fallback=True)
            case "auto":
                result = super().__str__()
            case "named":
                result = self.as_named(fallback=True)
            case "hex-short":
                result = self.as_hex(format="short")
            case "hex-long":
                result = self.as_hex(format="long")
            case "rgb":
                result = self.as_rgb(alpha_channel=formatter.alpha_channel)
            case "hsl":
                result = self.as_hsl(alpha_channel=formatter.alpha_channel)

        if (
            formatter.color_case == "upper"
            and not verbatim
            and result.startswith("#")
        ):
            result = result.upper()

        if not verbatim and result.endswith(")"):
            name_and_args = extract_function_name_and_args(result)
            assert name_and_args is not None

            func, args_str = name_and_args
            args = args_str.split(", ")

            result = serialize_function_call(func, *args)

            # Space-separated rgb()/hsl() may put alpha after a slash, but
            # not as a fourth bare argument. Comma-separated legacy syntax
            # already accepts the alpha as the fourth argument.
            if (
                formatter.color_mode in {"rgb", "hsl"}
                and self._rgba.alpha is not None
                and "," not in formatter.list_separator
            ):
                channels = formatter.list_separator.join(args[:3])
                result = f"{func}({channels} / {args[3]})"

        return result

    @override
    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.original()!r})"


ColorType: TypeAlias = Color
