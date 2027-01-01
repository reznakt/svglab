import json

import pydantic
import pytest
from typing_extensions import assert_type

from svglab import FloatPrecisionSettings, Formatter, PrecisionInterval


def test_formatter_precision() -> None:
    formatter = Formatter(
        general_precision=15,
        coordinate_precision=2,
        opacity_precision=0,
        angle_precision=-1,
        scale_precision=3,
    )
    assert_type(formatter.general_precision, FloatPrecisionSettings | None)
    assert_type(
        formatter.coordinate_precision, FloatPrecisionSettings | None
    )
    assert_type(formatter.opacity_precision, FloatPrecisionSettings | None)
    assert_type(formatter.angle_precision, FloatPrecisionSettings | None)
    assert_type(formatter.scale_precision, FloatPrecisionSettings | None)
    assert formatter.coordinate_precision is not None
    assert formatter.coordinate_precision.fallback == 2

    adapter = pydantic.TypeAdapter(Formatter)
    data = adapter.dump_python(formatter, mode="json", warnings="error")
    for name, precision in (
        ("general", 15),
        ("coordinate", 2),
        ("opacity", 0),
        ("angle", -1),
        ("scale", 3),
    ):
        assert data[f"{name}_precision"] == {
            "precision_table": [],
            "fallback": precision,
        }
    assert adapter.validate_python(data) == formatter


def test_precision_table() -> None:
    intervals = (PrecisionInterval(1, 2, 3), PrecisionInterval(0, 1, 4))
    for table in (
        intervals,
        list(intervals),
        (i for i in intervals),
        dict.fromkeys(intervals),
    ):
        settings = FloatPrecisionSettings(
            precision_table=table, fallback=5
        )
        assert_type(
            settings.precision_table, tuple[PrecisionInterval, ...]
        )
        assert settings.precision_table == intervals
        assert settings.get_precision(-1) == 3
        assert settings.get_precision(2) == 5

        formatter = Formatter(
            general_precision=settings, angle_precision=None
        )
        data = pydantic.TypeAdapter(Formatter).dump_python(
            formatter, mode="json", warnings="error"
        )
        assert data["angle_precision"] is None
        assert data["general_precision"] == {
            "precision_table": [
                {"start": 1, "end": 2, "precision": 3},
                {"start": 0, "end": 1, "precision": 4},
            ],
            "fallback": 5,
        }


def test_precision_validation() -> None:
    with pytest.raises(pydantic.ValidationError):
        Formatter(scale_precision=16)

    with pytest.raises(pydantic.ValidationError, match="Overlapping"):
        FloatPrecisionSettings(
            precision_table=[
                PrecisionInterval(0, 2, 3),
                PrecisionInterval(1, 3, 4),
            ]
        )


def test_precision_table_strict_json_round_trip() -> None:
    adapter = pydantic.TypeAdapter(FloatPrecisionSettings)
    for table in ([], [PrecisionInterval(0, 1, 2)]):
        settings = FloatPrecisionSettings(precision_table=table)
        data = adapter.dump_json(settings, warnings="error")
        assert adapter.validate_json(data, strict=True) == settings


def test_precision_table_stops_at_first_error() -> None:
    interval = PrecisionInterval(0, 1, 2)
    table = (item for item in (None, interval))
    adapter = pydantic.TypeAdapter(FloatPrecisionSettings)
    with pytest.raises(pydantic.ValidationError) as exc:
        adapter.validate_python({"precision_table": table})

    assert next(table, None) is interval
    (error,) = exc.value.errors()
    assert error["type"] == "dataclass_type"
    assert error["loc"] == ("precision_table", 0)


def test_precision_table_requires_iterable() -> None:
    adapter = pydantic.TypeAdapter(FloatPrecisionSettings)
    with pytest.raises(pydantic.ValidationError) as exc:
        adapter.validate_python({"precision_table": 1})

    assert exc.value.errors()[0]["type"] == "iterable_type"


@pytest.mark.parametrize("nested", [False, True])
def test_precision_table_filters(*, nested: bool) -> None:
    settings = FloatPrecisionSettings(
        precision_table=[
            PrecisionInterval(0, 1, 2),
            PrecisionInterval(1, 3, 4),
        ]
    )
    value = (
        Formatter(coordinate_precision=settings) if nested else settings
    )
    adapter = pydantic.TypeAdapter(type(value))
    exclude = {"precision_table": {0}}
    include = {"precision_table": {1: {"precision"}}}

    data = adapter.dump_python(
        value,
        mode="json",
        warnings="error",
        exclude={"coordinate_precision": exclude} if nested else exclude,
    )
    result = data["coordinate_precision"] if nested else data
    assert result["precision_table"] == [
        {"start": 1, "end": 3, "precision": 4}
    ]

    raw = adapter.dump_json(
        value,
        warnings="error",
        include={"coordinate_precision": include} if nested else include,
    )
    expected = {"precision_table": [{"precision": 4}]}
    assert json.loads(raw) == (
        {"coordinate_precision": expected} if nested else expected
    )
