import pytest
from typing_extensions import Literal

from svglab import Formatter, Rect, parse_svg


@pytest.mark.parametrize(
    ("color_mode", "alpha_channel", "list_separator", "expected"),
    [
        ("rgb", "float", " ", "rgba(255 0 0 / 0.5)"),
        ("rgb", "percentage", " ", "rgba(255 0 0 / 50%)"),
        ("hsl", "float", " ", "hsl(0 100% 50% / 0.5)"),
        ("hsl", "percentage", " ", "hsl(0 100% 50% / 50%)"),
        ("rgb", "float", ", ", "rgba(255, 0, 0, 0.5)"),
    ],
)
def test_colors_with_an_alpha_channel_are_written_in_valid_syntax(
    color_mode: Literal["rgb", "hsl"],
    alpha_channel: Literal["float", "percentage"],
    list_separator: Literal[" ", ",", ", "],
    expected: str,
) -> None:
    svg = parse_svg('<svg><rect fill="rgba(255, 0, 0, 0.5)"/></svg>')
    formatter = Formatter(
        color_mode=color_mode,
        alpha_channel=alpha_channel,
        list_separator=list_separator,
    )

    output = svg.find(Rect).to_xml(formatter=formatter)

    assert output == f'<rect fill="{expected}"/>'
    assert parse_svg(f"<svg>{output}</svg>") == svg
