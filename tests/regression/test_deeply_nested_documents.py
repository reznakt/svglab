from svglab import Formatter, G, Length, Rect, Scale, Svg, parse_svg


_DEPTH = 2000


def _nested_markup() -> str:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg">'
        + "<g>" * _DEPTH
        + "</g>" * _DEPTH
        + "</svg>"
    )


def _path_data_attr(svg: Svg) -> str:
    out = svg.to_xml(
        pretty=False,
        formatter=Formatter(path_data_shorthand_curve_commands="never"),
    )
    return out.split('d="', 1)[1].split('"', 1)[0]


def test_parse_svg_handles_deeply_nested_document() -> None:
    svg = parse_svg(_nested_markup())

    assert sum(1 for _ in svg.find_all("g")) == _DEPTH


def test_to_xml_handles_deeply_nested_document() -> None:
    svg = parse_svg(_nested_markup())

    xml = svg.to_xml(pretty=False)

    assert xml.count("<g") == _DEPTH


def test_reify_handles_deeply_nested_document() -> None:
    svg = Svg()
    node = svg

    for _ in range(_DEPTH):
        child = G()
        node.add_child(child)
        node = child

    leaf = Rect(width=Length(10), height=Length(10), transform=[Scale(2)])
    node.add_child(leaf)

    svg.reify()

    assert leaf.width == Length(20)
    assert leaf.transform is None


def test_long_smooth_quadratic_run_resolves_without_recursion() -> None:
    commands = "M 0,0 Q 1,0 1,1 " + "T 2,2 " * _DEPTH
    svg = parse_svg(
        '<svg xmlns="http://www.w3.org/2000/svg">'
        f'<path d="{commands}"/></svg>'
    )

    path_data = _path_data_attr(svg)

    assert "T" not in path_data
    assert path_data.startswith("M0,0 Q1,0 1,1 1,2 2,2 3,2 2,2")


def test_long_quadratic_run_applies_shorthand_without_recursion() -> None:
    cmds = ["M 0,0"]
    cmds.extend(
        f"Q {'0,0' if i % 2 == 0 else '2,0'} 1,0" for i in range(_DEPTH)
    )
    svg = parse_svg(
        '<svg xmlns="http://www.w3.org/2000/svg">'
        f'<path d="{" ".join(cmds)}"/></svg>'
    )

    out = svg.to_xml(
        pretty=False,
        formatter=Formatter(path_data_shorthand_curve_commands="always"),
    )
    path_data = out.split('d="', 1)[1].split('"', 1)[0]

    assert "Q" not in path_data
    assert path_data.startswith("M0,0 T1,0")
