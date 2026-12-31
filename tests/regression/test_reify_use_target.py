import copy

import pytest

from svglab import G, Rect, parse_svg
from tests.conftest import assert_svg_visually_equal


def test_reify_preserves_use_with_duplicate_ids() -> None:
    original = parse_svg("""
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 200">
            <g transform="translate(20 20)">
                <g id="t"><rect width="30" height="30" fill="green"/></g>
            </g>
            <g id="t"><rect x="150" width="30" height="30" fill="red"/></g>
            <use href="#t" x="100" y="100"/>
        </svg>
    """)
    reified = copy.deepcopy(original)

    reified.reify()

    assert_svg_visually_equal(original, reified)


@pytest.mark.parametrize("href", ["href", "xlink:href"])
def test_reify_subtree_preserves_use_outside_it(href: str) -> None:
    original = parse_svg(f"""
        <svg xmlns:xlink="http://www.w3.org/1999/xlink"
             width="200" height="200">
            <g transform="translate(10 20)">
                <g>
                    <rect id="r" width="20" height="30"/>
                    <rect transform="translate(40 0)" width="10" height="10"/>
                </g>
            </g>
            <use {href}="#r" x="100" y="100"/>
        </svg>
    """)
    reified = copy.deepcopy(original)

    reified.find(G).reify()

    # A local transform on an unrelated sibling is still safe to apply.
    _, sibling = reified.find_all(Rect)
    assert sibling.transform is None
    assert_svg_visually_equal(original, reified)


def test_external_use_does_not_protect_a_local_id() -> None:
    svg = parse_svg("""
        <svg>
            <g transform="translate(20 20)">
                <rect id="r" width="10" height="10"/>
            </g>
            <use href="other.svg#r"/>
        </svg>
    """)

    svg.reify()

    assert svg.find(G).transform is None
