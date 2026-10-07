from __future__ import annotations

import dataclasses
import enum
import json
import uuid
from collections import OrderedDict
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal

import pydantic
import pytest
from fastapi.encoders import jsonable_encoder

from app import serialization
from app.serialization import AgnesJSONResponse, encode_datetime


def _reference_render(content):
    return json.dumps(
        jsonable_encoder(content, custom_encoder={datetime: encode_datetime}),
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    ).encode("utf-8")


class _Color(enum.Enum):
    RED = "red"


class _Level(enum.IntEnum):
    HIGH = 3


class _Mode(str, enum.Enum):
    LIVE = "live"


@dataclasses.dataclass
class _Point:
    x: int
    at: datetime


class _Row(pydantic.BaseModel):
    name: str
    seen: datetime
    tags: list[str] = []


_NAIVE = datetime(2026, 10, 7, 6, 0, 1, 123456, tzinfo=UTC).replace(tzinfo=None)
_AWARE = datetime(2026, 10, 7, 8, 0, tzinfo=timezone(timedelta(hours=2)))

_CASES = [
    None,
    True,
    0,
    -1.5,
    'žluťoučký kůň   "quoted" \\ <tag>',
    [],
    {},
    {"rows": [[1, "a", None, 2.5, True]], "columns": ["n", "s", "z", "f", "b"]},
    {"naive": _NAIVE, "aware": _AWARE, "date": date(2026, 1, 2), "delta": timedelta(seconds=90)},
    {"decimal_int": Decimal(10), "decimal_frac": Decimal("1.25"), "uuid": uuid.UUID(int=7)},
    {"enum": _Color.RED, "int_enum": _Level.HIGH, "str_enum": _Mode.LIVE},
    {"set": {3}, "frozenset": frozenset({"x"}), "tuple": (1, (2, 3)), "bytes": b"abc"},
    {"dataclass": _Point(1, _NAIVE), "model": _Row(name="r", seen=_NAIVE, tags=["t"])},
    [_Row(name="a", seen=_AWARE), {"nested": [{"deep": [_NAIVE, {"k": _Color.RED}]}]}],
    OrderedDict([("b", 1), ("a", 2)]),
    {1: "int key", None: "none key", False: "bool key", 2.5: "float key"},
    {_Mode.LIVE: "str enum key", _NAIVE: "datetime key", uuid.UUID(int=1): "uuid key"},
]


@pytest.mark.parametrize("content", _CASES, ids=range(len(_CASES)))
def test_render_matches_the_jsonable_encoder_reference(content):
    assert AgnesJSONResponse(content=content).body == _reference_render(content)


def test_render_refuses_nan_like_the_reference():
    with pytest.raises(ValueError):
        _reference_render({"x": float("nan")})
    with pytest.raises(ValueError):
        AgnesJSONResponse(content={"x": float("nan")})


def test_large_query_result_renders_without_a_python_level_walk(monkeypatch):
    rows = [[i, f"name-{i}", i * 1.5, None, True, "2026-10-07"] for i in range(60_000)]
    content = {"columns": ["a", "b", "c", "d", "e", "f"], "rows": rows, "row_count": len(rows), "truncated": False}
    reference = _reference_render(content)

    calls = []

    def _counting_encoder(*args, **kwargs):
        calls.append(args)
        return jsonable_encoder(*args, **kwargs)

    monkeypatch.setattr(serialization, "jsonable_encoder", _counting_encoder)

    assert AgnesJSONResponse(content=content).body == reference
    assert calls == []


def test_only_non_native_values_take_the_encoder(monkeypatch):
    calls = []

    def _counting_encoder(value, *args, **kwargs):
        calls.append(value)
        return jsonable_encoder(value, *args, **kwargs)

    monkeypatch.setattr(serialization, "jsonable_encoder", _counting_encoder)
    content = {"rows": [[1, "a"], [2, "b"]], "id": uuid.UUID(int=3), "at": _NAIVE}

    assert AgnesJSONResponse(content=content).body == _reference_render(content)
    assert calls == [uuid.UUID(int=3)]
