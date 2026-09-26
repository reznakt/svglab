"""Utilities for working with Pydantic."""

import copy
import functools
import re
import reprlib
from collections.abc import Callable, Iterator

import pydantic
from typing_extensions import (
    TYPE_CHECKING,
    Annotated,
    ClassVar,
    Final,
    TypeAlias,
    TypeVar,
    TypeVarTuple,
    dataclass_transform,
    overload,
    override,
)

from svglab.constants import XML_WHITESPACE


_T = TypeVar("_T")
_ListOrTupleT = TypeVar("_ListOrTupleT", list[str], tuple[str, ...])
_BaseModelT = TypeVar("_BaseModelT", bound=pydantic.BaseModel)
_ClsT = TypeVar("_ClsT", bound=type)

_Ts = TypeVarTuple("_Ts")


Attr: TypeAlias = _T | None
"""Pydantic field for an attribute."""


DATACLASS_CONFIG: Final = pydantic.ConfigDict(
    allow_inf_nan=False,
    defer_build=True,
    extra="forbid",
    strict=True,
    validate_default=True,
    validate_assignment=True,
    validate_return=True,
)


# Wrapper around pydantic.dataclasses.dataclass with correct type preservation.
# This is needed because mypy, even with pydantic's plugin, rejects the
# constructor arguments of classes decorated with pydantic's own decorator.
if TYPE_CHECKING:
    # At type-checking time, use a properly typed decorator that preserves
    # the class type
    @overload
    def dataclass(cls: _ClsT) -> _ClsT: ...

    @overload
    def dataclass(
        *,
        frozen: bool = False,
        kw_only: bool = False,
        config: pydantic.ConfigDict | None = None,
    ) -> Callable[[_ClsT], _ClsT]: ...

    @dataclass_transform(frozen_default=False, kw_only_default=False)
    def dataclass(  # ruff: ignore[D103]
        cls: _ClsT | None = None,
        *,
        frozen: bool = False,
        kw_only: bool = False,
        config: pydantic.ConfigDict | None = None,
    ) -> _ClsT | Callable[[_ClsT], _ClsT]: ...

else:
    dataclass = pydantic.dataclasses.dataclass


def convert(
    source: pydantic.BaseModel,
    target_type: type[_BaseModelT],
    *,
    strict: bool | None = None,
    deepcopy: bool = True,
) -> _BaseModelT:
    """Convert a pydantic model to another pydantic model.

    Fields that are defined on both models and are not `None` are copied over.
    If the source model has extra fields, they are included in the new model as
    well. Other fields are discarded.

    Fields that are not part of the initializer are never copied. Such fields
    hold state that belongs to the source instance rather than to its value.
    Copying them is meaningless at best; in the case of a back reference such
    as the parent of an element, it would deep copy the whole document.

    If `deepcopy` is set to `False`, the source model instance should not be
    used after the conversion, as the new model will hold references to the
    source model's fields.

    Args:
        source: The source model to convert.
        target_type: The target model type.
        strict: Whether to use pydantic's strict mode when instantiating the
            new model.
        deepcopy: Whether to create deep copies of the fields.

    Returns:
        The converted model.

    """
    target_fields = target_type.model_fields
    common_fields = {
        name
        for name in type(source).model_fields.keys() & target_fields.keys()
        if target_fields[name].init is not False
    }

    data = {
        field: value
        for field in common_fields
        if (value := getattr(source, field)) is not None
    }

    if source.model_extra is not None:
        data |= source.model_extra

    if deepcopy:
        data = copy.deepcopy(data)

    return target_type.model_validate(data, strict=strict)


def _parse_list(
    text: str, /, collection: type[_ListOrTupleT] = list
) -> _ListOrTupleT:
    """Parse a string into a list of strings.

    Items are separated by whitespace or commas. Empty items are dropped.

    Args:
        text: The string to parse.
        collection: The type of collection to return.

    Returns:
        A collection of strings.

    Examples:
        >>> _parse_list("a b c")
        ['a', 'b', 'c']
        >>> _parse_list("a, b, c")
        ['a', 'b', 'c']
        >>> _parse_list("a b, c")
        ['a', 'b', 'c']
        >>> _parse_list("a,b,c")
        ['a', 'b', 'c']
        >>> _parse_list("  a , b  ")
        ['a', 'b']
        >>> _parse_list("a,,b")
        ['a', 'b']
        >>> _parse_list("")
        []
        >>> _parse_list("a b", tuple)
        ('a', 'b')

    """
    result = (
        part
        for part in re.split(r"\s+|\s*,\s*", text, flags=re.ASCII)
        if part
    )
    return collection(result)


_QUOTED_OR_UNSEPARATED: Final = re.compile(
    r"""(?:"[^"]*"|'[^']*'|[^,])+"""
)


def _parse_comma_separated_list(text: str, /) -> Iterator[str]:
    """Lazily parse a string into strings separated by commas.

    Whitespace around an item is dropped, whitespace inside it is kept, and a
    comma inside a quoted string does not separate anything.

    Args:
        text: The string to parse.

    Returns:
        An iterator over the items.

    Examples:
        >>> list(_parse_comma_separated_list("Arial, sans-serif"))
        ['Arial', 'sans-serif']
        >>> list(_parse_comma_separated_list("Times New Roman,serif"))
        ['Times New Roman', 'serif']
        >>> list(_parse_comma_separated_list("'Foo, Bar', serif"))
        ["'Foo, Bar'", 'serif']
        >>> list(_parse_comma_separated_list(""))
        []

    """
    # the regex is only needed to keep quoted commas together; a plain split
    # is several times faster on the common unquoted case
    parts = (
        _QUOTED_OR_UNSEPARATED.findall(text)
        if "'" in text or '"' in text
        else text.split(",")
    )
    return (item for part in parts if (item := part.strip()))


def _get_validator(
    func: Callable[[str], object], /
) -> pydantic.BeforeValidator:
    def validator(value: object) -> object:
        return func(value) if isinstance(value, str) else value

    return pydantic.BeforeValidator(validator)


def _parse_semicolon_list(text: str, /) -> list[str]:
    """Parse a string into a list of strings.

    Items are separated by semicolons. Whitespace around the separators is
    ignored and empty items are dropped.

    Args:
        text: The string to parse.

    Returns:
        A list of strings.

    Examples:
        >>> _parse_semicolon_list("0;0.5;1")
        ['0', '0.5', '1']
        >>> _parse_semicolon_list("0s; click; 2s")
        ['0s', 'click', '2s']
        >>> _parse_semicolon_list("0;")
        ['0']
        >>> _parse_semicolon_list("")
        []

    """
    return [
        item
        for part in text.split(";")
        if (item := part.strip(XML_WHITESPACE))
    ]


class SemicolonSeparated(list[_T]):
    """A list whose items are separated by semicolons when serialized.

    SVG separates the items of the animation attributes `begin`, `end`,
    `values`, `keyTimes`, `keySplines` and `keyPoints` with semicolons,
    whatever separator the formatter uses for other lists.
    """


List: TypeAlias = Annotated[
    list[_T],
    _get_validator(functools.partial(_parse_list, collection=list)),
]
"""
Pydantic field for a whitespace- or comma-separated list. Uses
`_parse_list` as a validator.
"""

SemicolonList: TypeAlias = Annotated[
    list[_T],
    _get_validator(_parse_semicolon_list),
    pydantic.AfterValidator(SemicolonSeparated),
]
"""
Pydantic field for a semicolon-separated list. Uses `_parse_semicolon_list`
as a validator and stores the items in a `SemicolonSeparated` list.
"""

CommaList: TypeAlias = Annotated[
    list[_T],
    # strict mode only accepts an actual list, so materialize it here
    _get_validator(lambda text: list(_parse_comma_separated_list(text))),
]
"""Pydantic field for a list of strings separated by commas.

Uses `_parse_comma_separated_list` as a validator. The attribute must also be
listed in `serialize._COMMA_SEPARATED_ATTRS` to be serialized with commas.
"""

Tuple: TypeAlias = Annotated[
    tuple[*_Ts],
    _get_validator(functools.partial(_parse_list, collection=tuple)),
]
"""
Pydantic field for a whitespace- or comma-separated tuple. Uses
`_parse_list` as a validator.
"""


class BaseModel(pydantic.BaseModel):
    """Pydantic BaseModel with sane defaults and a few extra tweaks."""

    model_config: ClassVar[pydantic.ConfigDict] = pydantic.ConfigDict(
        allow_inf_nan=False,
        defer_build=True,
        extra="forbid",
        strict=True,
        validate_assignment=True,
        validate_default=True,
        validate_return=True,
    )

    # patch pydantic's __repr__ so that it doesn't break on cyclic models
    # see https://github.com/pydantic/pydantic/issues/9424
    @reprlib.recursive_repr()
    @override
    def __repr__(self) -> str:
        return super().__repr__()

    @override
    def __str__(self) -> str:
        return repr(self)
