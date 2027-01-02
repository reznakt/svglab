from svglab import parse_svg


def test_deeply_nested_document_parses_and_serializes() -> None:
    depth = 2000
    markup = (
        '<svg xmlns="http://www.w3.org/2000/svg">'
        + "<g>" * depth
        + "</g>" * depth
        + "</svg>"
    )

    xml = parse_svg(markup).to_xml(pretty=False)

    assert xml.count("<g") == depth
