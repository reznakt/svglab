"""Definitions of the <IRI> and <FuncIRI> types."""

from __future__ import annotations

import dataclasses
import functools

import pydantic
import rfc3986.misc
from typing_extensions import Annotated, Self, TypeAlias, final, override

from svglab.models import DATACLASS_CONFIG, dataclass
from svglab.protocols import CustomSerializable


@dataclass(frozen=True, kw_only=True, config=DATACLASS_CONFIG)
class Iri(CustomSerializable):
    """Represents the SVG `<IRI>` type.

    The <IRI> type is a string that represents an Internationalized Resource
    Identifier (IRI). An IRI is a generalization of a URL that allows for
    characters outside the ASCII range.

    """

    scheme: str | None = None
    """The scheme of the IRI, e.g. 'http', 'https', 'ftp', etc."""

    authority: str | None = None
    """The authority of the IRI, e.g. 'www.example.com' or 'example.com'."""

    path: str | None = None
    """The path on the server, e.g. '/path/to/resource'."""

    query: str | None = None
    """
    The query string of the IRI, without the leading `?`, e.g. 'key=value'
    in 'https://example.com/path?key=value'.
    """

    fragment: str | None = None
    """
    The fragment identifier of the IRI, without the leading `#`, e.g.
    'section1' in 'https://example.com/path#section1'.
    """

    @functools.cached_property
    def is_local(self) -> bool:
        """Whether this is a local IRI reference.

        An IRI is considered local if it has a fragment identifier and no
        scheme, authority, path, or query.

        This is useful for identifying references to elements within the same
        document, for example, when using `url(#id)` in `fill` or `stroke`
        attributes.

        Examples:
            >>> Iri(fragment="section1").is_local
            True
            >>> Iri(path="/a", fragment="section1").is_local
            False
            >>> Iri(path="/a").is_local
            False

        """
        return (
            self.scheme is None
            and self.authority is None
            and self.path is None
            and self.query is None
            and self.fragment is not None
        )

    @functools.cached_property
    def iri(self) -> str:
        """The full IRI as a string."""
        iri = rfc3986.IRIReference(
            scheme=self.scheme,
            authority=self.authority,
            path=self.path,
            query=self.query,
            fragment=self.fragment,
        )

        return iri.unsplit()

    def to_func_iri(self) -> FuncIri:
        """Convert this Iri to a FuncIri."""
        return FuncIri(**dataclasses.asdict(self))

    @override
    def serialize(self) -> str:
        return self.iri

    @classmethod
    def from_str(cls, iri: str, /) -> Self:
        """Parse an IRI from a string.

        Args:
            iri: The IRI string to parse. For example 'http://example.com'.

        Returns:
            An instance of the Iri class with the parsed components.

        """
        if iri.startswith("#"):
            return cls(fragment=iri[1:])

        match = rfc3986.misc.IRI_MATCHER.match(iri)
        assert match is not None  # every component is optional
        parsed = rfc3986.IRIReference(**match.groupdict())

        return cls(
            scheme=parsed.scheme,
            authority=parsed.authority,
            path=parsed.path,
            query=parsed.query,
            fragment=parsed.fragment,
        )


@final
@dataclass(frozen=True, config=DATACLASS_CONFIG)
class FuncIri(Iri):
    """Represents the SVG `<FuncIRI>` type.

    <FuncIRI> represents the functional notation for an IRI. The format is
    `url(<IRI>)`, where `<IRI>` is an IRI. A paint may name a fallback after
    it, as in `url(#gradient) red`, to be used if the reference cannot be
    resolved.
    """

    fallback: str | None = None
    """What follows the reference, as written: the paint to fall back on."""

    @functools.cached_property
    def func_iri(self) -> str:
        """The full functional IRI as a string, fallback included."""
        return (
            f"url({self.iri}) {self.fallback}"
            if self.fallback
            else f"url({self.iri})"
        )

    def to_iri(self) -> Iri:
        """Convert this FuncIri to an Iri, dropping any fallback."""
        fields = dataclasses.asdict(self)
        del fields["fallback"]

        return Iri(**fields)

    @override
    def serialize(self) -> str:
        return self.func_iri

    @classmethod
    @override
    def from_str(cls, iri: str, /) -> Self:
        """Parse a functional IRI from a string.

        Args:
            iri: The string to parse, such as `url(#id)` or `url(#id) red`.

        Returns:
            An instance of the FuncIri class with the parsed components.

        Raises:
            ValueError: If the string is not a functional IRI.

        Examples:
            >>> paint = FuncIri.from_str("url(#a) rgb(0, 0, 0)")
            >>> paint.fragment, paint.fallback
            ('a', 'rgb(0, 0, 0)')
            >>> FuncIri.from_str("url(#a)").func_iri
            'url(#a)'

        """
        inside, closed, rest = iri[4:].partition(")")
        fallback = rest.strip() or None

        if (
            not iri.lower().startswith("url(")
            or not closed
            or (fallback is not None and not _is_paint(fallback))
        ):
            msg = f"Invalid FuncIri: {iri}"
            raise ValueError(msg)

        inside = inside.strip()

        if (
            len(inside) > 1
            and inside[0] == inside[-1]
            and inside[0] in "'\""
        ):
            inside = inside[1:-1]

        return dataclasses.replace(
            super().from_str(inside), fallback=fallback
        )


def _is_paint(text: str, /) -> bool:
    """Check whether the text names a paint a reference may fall back on."""
    from svglab.attrparse.color import Color  # ruff: ignore[PLC0415]

    if text in {"none", "currentColor"}:
        return True

    try:
        Color(text)
    except ValueError:
        return False

    return True


IriType: TypeAlias = Annotated[
    Iri,
    pydantic.BeforeValidator(
        lambda v: Iri.from_str(v) if isinstance(v, str) else v
    ),
    pydantic.AfterValidator(
        lambda v: v.to_iri() if isinstance(v, FuncIri) else v
    ),
]
FuncIriType: TypeAlias = Annotated[
    FuncIri,
    pydantic.BeforeValidator(
        lambda v: FuncIri.from_str(v) if isinstance(v, str) else v
    ),
]
