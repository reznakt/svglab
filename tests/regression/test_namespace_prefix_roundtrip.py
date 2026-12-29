from svglab import parse_svg


def test_serializing_twice_does_not_add_svg_prefixes() -> None:
    src = (
        '<svg xmlns:svg="http://www.w3.org/2000/svg" '
        'xmlns="http://www.w3.org/2000/svg"><rect/></svg>'
    )

    once = parse_svg(src).to_xml(pretty=False)
    twice = parse_svg(once).to_xml(pretty=False)

    assert once == twice
    assert "<svg:" not in twice


def test_explicit_svg_prefixes_are_preserved() -> None:
    src = (
        '<svg xmlns="http://www.w3.org/2000/svg" '
        'xmlns:svg="http://www.w3.org/2000/svg"><svg:rect/></svg>'
    )

    xml = parse_svg(src).to_xml(pretty=False)

    assert xml == (
        '<svg xmlns="http://www.w3.org/2000/svg" '
        'xmlns:svg="http://www.w3.org/2000/svg"><svg:rect/></svg>'
    )
