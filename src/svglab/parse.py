"""Logic for parsing SVG documents."""

import collections
import contextlib
import pathlib
import warnings

import bs4
import pydantic
from typing_extensions import Final, Literal, TypeAlias, cast

from svglab.constants import XML_WHITESPACE
from svglab.elements.elements import Svg
from svglab.elements.names import ELEMENT_NAME_TO_NORMALIZED
from svglab.entities import (
    CData,
    Comment,
    Element,
    Entity,
    RawText,
    UnknownElement,
)
from svglab.errors import SvgInvalidAttributeWarning
from svglab.protocols import SupportsRead
from svglab.utils.miscutils import get_all_subclasses


warnings.filterwarnings("ignore", category=bs4.XMLParsedAsHTMLWarning)

_Markup: TypeAlias = (
    str | bytes | SupportsRead[str] | SupportsRead[bytes] | pathlib.Path
)
_InvalidAttrs: TypeAlias = Literal["raise", "warn", "drop"]
_DroppedAttr: TypeAlias = tuple[str, str, str | None]


_ELEMENT_NAME_TO_CLASS: Final = {
    ELEMENT_NAME_TO_NORMALIZED.inverse[cls.__name__]: cls
    for cls in get_all_subclasses(Element)
    if cls.__name__ in ELEMENT_NAME_TO_NORMALIZED.inverse
}

_BS_TO_TEXT_ELEMENT: Final[
    dict[type[bs4.NavigableString], type[CData | Comment | RawText]]
] = {bs4.CData: CData, bs4.Comment: Comment, bs4.NavigableString: RawText}


def _get_root_svg_fragments(soup: bs4.Tag) -> list[bs4.Tag]:
    """Find all root SVG fragments in the given BeautifulSoup object.

    The function performs a breadth-first search until it finds an
    SVG fragment. It then returns a list of all SVG fragments found in the same
    depth of the tree. This allows us to consider an SVG fragment as a root
    element when using HTML parsers that implicitly wrap the document in
    certain HTML elements (e.g., <html>).

    Only fragments at that one depth count. An `<svg>` nested inside another
    establishes a viewport within the document; it is not a second root.

    Args:
        soup: A BeautifulSoup `Tag` object representing the root of the
            document.

    Returns:
        A list of SVG fragments found in the document.

    Examples:
        >>> soup = bs4.BeautifulSoup(
        ...     "<svg><rect/></svg>", features="lxml-xml"
        ... )
        >>> _get_root_svg_fragments(soup)
        [<svg><rect/></svg>]
        >>> soup = bs4.BeautifulSoup(
        ...     "<svg><rect/></svg>", features="html.parser"
        ... )
        >>> _get_root_svg_fragments(soup)
        [<svg><rect></rect></svg>]
        >>> soup = bs4.BeautifulSoup(
        ...     "<svg><svg/></svg>", features="lxml-xml"
        ... )
        >>> _get_root_svg_fragments(soup)
        [<svg><svg/></svg>]
        >>> soup = bs4.BeautifulSoup(
        ...     "<div><p/><svg/><svg/></div>", features="lxml-xml"
        ... )
        >>> _get_root_svg_fragments(soup)
        [<svg/>, <svg/>]
        >>> soup = bs4.BeautifulSoup("<div/>", features="lxml-xml")
        >>> _get_root_svg_fragments(soup)
        []

    """
    queue: collections.deque[bs4.Tag] = collections.deque([soup])

    while queue:
        node = queue.popleft()

        if svg_fragments := node.find_all("svg", recursive=False):
            return svg_fragments

        queue.extend(
            child for child in node.children if isinstance(child, bs4.Tag)
        )

    return []


def _validate_element(
    element_class: type[Element],
    attrs: dict[str, str | None],
    *,
    element_name: str,
    invalid_attrs: _InvalidAttrs,
    dropped: list[_DroppedAttr],
) -> Element:
    """Validate the attributes of an element, dropping invalid ones if asked.

    Args:
        element_class: The class of the element to create.
        attrs: The attributes of the element, keyed by their names in the
            markup.
        element_name: The name of the element in the markup.
        invalid_attrs: What to do with attributes that cannot be parsed.
        dropped: A list to which every dropped attribute is appended as
            an (element name, attribute name, value) tuple.

    Returns:
        The validated element.

    Raises:
        pydantic.ValidationError: If an attribute cannot be parsed and
            `invalid_attrs` is 'raise'.

    """
    try:
        return element_class.model_validate(attrs, strict=False)
    except pydantic.ValidationError as e:
        if invalid_attrs == "raise":
            raise

        invalid = {error["loc"][0] for error in e.errors()}

        dropped.extend(
            (element_name, name, value)
            for name, value in attrs.items()
            if name in invalid
        )

        return element_class.model_validate(
            {k: v for k, v in attrs.items() if k not in invalid},
            strict=False,
        )


def _convert_element(
    backend: bs4.PageElement,
    *,
    invalid_attrs: _InvalidAttrs,
    dropped: list[_DroppedAttr],
) -> Entity | None:
    """Convert a BeautifulSoup element to an `Entity` instance.

    Args:
        backend: A BeautifulSoup element to convert.
        invalid_attrs: What to do with attributes that cannot be parsed.
        dropped: A list to which every dropped attribute is appended.

    Returns:
        An `Entity` instance representing the given BeautifulSoup element,
        or `None` if it has no counterpart (such as whitespace-only text or
        a processing instruction).

    Raises:
        pydantic.ValidationError: If an attribute cannot be parsed and
            `invalid_attrs` is 'raise'.

    """
    match backend:
        case bs4.NavigableString():
            cls = _BS_TO_TEXT_ELEMENT.get(type(backend))

            if cls is None:
                return None

            return (
                None if not backend.strip(XML_WHITESPACE) else cls(backend)
            )
        case bs4.Tag():
            element_class = _ELEMENT_NAME_TO_CLASS.get(
                backend.name, UnknownElement
            )

            attrs = {"prefix": backend.prefix or None} | {
                k: str(v).strip(XML_WHITESPACE)
                for k, v in backend.attrs.items()
            }

            if element_class is UnknownElement:
                attrs["element_name"] = backend.name

            return _validate_element(
                element_class,
                attrs,
                element_name=backend.name,
                invalid_attrs=invalid_attrs,
                dropped=dropped,
            )
        case _:
            return None


def _convert_tree(
    backend: bs4.Tag,
    *,
    invalid_attrs: _InvalidAttrs,
    dropped: list[_DroppedAttr],
) -> Element:
    """Convert a BeautifulSoup element and its descendants into entities.

    Args:
        backend: The BeautifulSoup element to convert.
        invalid_attrs: What to do with attributes that cannot be parsed.
        dropped: A list to which every dropped attribute is appended.

    Returns:
        The converted element.

    Raises:
        pydantic.ValidationError: If an attribute cannot be parsed and
            `invalid_attrs` is 'raise'.

    """
    root = _convert_element(
        backend, invalid_attrs=invalid_attrs, dropped=dropped
    )
    assert isinstance(root, Element)  # a tag always converts to an element

    stack = [(child, root) for child in reversed(backend.contents)]

    while stack:
        child_backend, parent = stack.pop()
        child = _convert_element(
            child_backend, invalid_attrs=invalid_attrs, dropped=dropped
        )

        if child is None:
            continue

        parent.add_child(child)

        if isinstance(child, Element) and isinstance(
            child_backend, bs4.Tag
        ):
            stack.extend(
                (grandchild, child)
                for grandchild in reversed(child_backend.contents)
            )

    return root


def _get_markup_head(markup: str | bytes, limit: int = 30) -> str:
    match markup:
        case str():
            return (
                markup if len(markup) <= limit else f"{markup[:limit]}..."
            )
        case bytes():
            return _get_markup_head(
                markup.decode(errors="replace"), limit=limit
            )


def parse_svg(
    markup: _Markup,
    /,
    *,
    parser: Literal[
        "html.parser", "lxml", "lxml-xml", "html5lib"
    ] = "lxml-xml",
    invalid_attrs: Literal["raise", "warn", "drop"] = "raise",
) -> Svg:
    """Parse an SVG document.

    The document must be a valid XML document containing a single SVG
    document fragment.

    Args:
        markup: Representation of the SVG document to parse. Can be a

            - `str` - SVG markup as a string.
            - `bytes` - SVG markup as bytes.
            - `SupportsRead[str]` - A file-like object that returns strings.
            - `SupportsRead[bytes]` - A file-like object that returns bytes.
            - `pathlib.Path` - A path to a file containing the SVG markup.

        parser: The name of the parser to use. Defaults to 'lxml-xml'.
            'html5lib' requires the `html5lib` extra to be installed
            (`pip install svglab[html5lib]`).

        invalid_attrs: What to do with an attribute whose value cannot be
            parsed. Defaults to 'raise'.

            - 'raise' - Raise a `ValueError`.
            - 'warn' - Drop the attribute and emit a
              `SvgInvalidAttributeWarning` for it.
            - 'drop' - Drop the attribute silently.

            A dropped attribute is treated as absent, which is how
            renderers treat an invalid value. This also drops valid values
            that svglab does not support yet. Markup that does not
            contain a single SVG document fragment raises in every mode.

    Returns:
        The parsed SVG document in the form of an `Svg` instance.

    Raises:
        ValueError: If the markup does not contain a single SVG
            document fragment, or if an attribute value cannot be parsed
            and `invalid_attrs` is 'raise'
        ImportError: If `parser` is 'html5lib' and the `html5lib` extra
            is not installed
        bs4.FeatureNotFound: If any other parser is not available
        OSError: If the file cannot be read

    Examples:
        >>> parse_svg("<svg><rect/></svg>")
        Svg(children=[Rect()])
        >>> parse_svg(b"<svg><rect/></svg>")
        Svg(children=[Rect()])
        >>> parse_svg(
        ...     "<html><body><svg><rect/></svg></body></html>",
        ...     parser="html.parser",
        ... )
        Svg(children=[Rect()])
        >>> parse_svg(
        ...     '<svg version="1"><rect/></svg>', invalid_attrs="drop"
        ... )
        Svg(children=[Rect()])
        >>> parse_svg("<div><svg/><svg/></div>")
        Traceback (most recent call last):
            ...
        ValueError: Expected one <svg> element, found 2; ...
        >>> parse_svg("<div/>")
        Traceback (most recent call last):
            ...
        ValueError: Expected one <svg> element, found 0; ...

    """
    with contextlib.ExitStack() as stack:
        if isinstance(markup, pathlib.Path):
            markup = stack.enter_context(markup.open("rb"))

        if isinstance(markup, SupportsRead):
            markup = markup.read()

        try:
            soup = bs4.BeautifulSoup(
                markup, features=parser, multi_valued_attributes=None
            )
        except bs4.FeatureNotFound as e:
            if parser != "html5lib":
                raise

            msg = (
                "The 'html5lib' parser requires the `html5lib` extra "
                "(`pip install svglab[html5lib]`)."
            )

            raise ImportError(msg) from e

    svg_fragments = _get_root_svg_fragments(soup)

    if len(svg_fragments) != 1:
        markup_head = _get_markup_head(markup)
        msg = (
            f"Expected one <svg> element, found {len(svg_fragments)}; this "
            f"does not look like a well-formed SVG (markup: {markup_head})."
        )

        raise ValueError(msg)

    dropped: list[_DroppedAttr] = []
    svg = cast(
        Svg,
        _convert_tree(
            svg_fragments[0], invalid_attrs=invalid_attrs, dropped=dropped
        ),
    )

    if invalid_attrs == "warn":
        for element_name, attr_name, value in dropped:
            warnings.warn(
                f"Dropped invalid attribute {attr_name}={value!r} "
                f"on <{element_name}>",
                SvgInvalidAttributeWarning,
                stacklevel=2,
            )

    return svg
