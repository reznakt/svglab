import pytest

from svglab import Formatter, parse_svg


@pytest.mark.parametrize("color_mode", ["rgb", "hsl"])
@pytest.mark.parametrize("alpha_channel", ["float", "percentage"])
def test_space_separated_alpha_colors_use_a_slash(
    color_mode: str, alpha_channel: str
) -> None:
    svg = parse_svg('<svg><rect fill="rgba(255, 0, 0, 0.5)"/></svg>')
    formatter = Formatter(
        color_mode=color_mode,  # type: ignore[arg-type]
        alpha_channel=alpha_channel,  # type: ignore[arg-type]
    )

    xml = svg.to_xml(pretty=False, formatter=formatter)

    assert " / " in xml
    assert parse_svg(xml) == svg


def test_comma_separated_alpha_colors_keep_legacy_syntax() -> None:
    svg = parse_svg('<svg><rect fill="rgba(255, 0, 0, 0.5)"/></svg>')
    formatter = Formatter(color_mode="rgb", list_separator=", ")

    xml = svg.to_xml(pretty=False, formatter=formatter)

    assert 'fill="rgba(255, 0, 0, 0.5)"' in xml
    assert parse_svg(xml) == svg
