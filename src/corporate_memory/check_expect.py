from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

EXPECT_KEYS = ("must_contain", "must_not_contain", "must_state", "tables", "metrics", "expected_source", "rubric")
MAX_LITERALS = 5
MAX_LITERAL_CHARS = 120
MAX_STATE_CHARS = 300
MAX_IDS = 5
MAX_RUBRIC = 4
_ID = re.compile(r"^[A-Za-z0-9_.:/-]{1,200}$")
SOURCE_KINDS = ("memory_item", "annotation")
BENCHMARK_ITEM_KEY = "memory_item_for"


class ExpectError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class CheckExpect:
    must_contain: tuple[str, ...]
    must_not_contain: tuple[str, ...]
    tables: tuple[str, ...]
    metrics: tuple[str, ...]
    expected_source: dict | None
    must_state: str | None = None
    rubric: tuple[str, ...] = ()


def normalise_text(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(text or "")).casefold().split())


def _strings(raw: Any, code: str) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)) or not all(isinstance(v, str) for v in raw):
        raise ExpectError(code)
    return list(raw)


def _literals(raw: Any) -> tuple[str, ...]:
    values = _strings(raw, "invalid_literal")
    if len(values) > MAX_LITERALS:
        raise ExpectError("too_many_literals")
    for value in values:
        if not value.strip():
            raise ExpectError("empty_literal")
        if len(value) > MAX_LITERAL_CHARS:
            raise ExpectError("literal_too_long")
    return tuple(values)


def _ids(raw: Any) -> tuple[str, ...]:
    values = _strings(raw, "invalid_id")
    if len(values) > MAX_IDS or any(not _ID.match(v) for v in values):
        raise ExpectError("invalid_id")
    return tuple(values)


def _state(raw: Any) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ExpectError("invalid_state")
    if not raw.strip():
        raise ExpectError("empty_state")
    if len(raw) > MAX_STATE_CHARS:
        raise ExpectError("state_too_long")
    return raw


def _rubric(raw: Any) -> tuple[str, ...]:
    values = _strings(raw, "invalid_rubric")
    if len(values) > MAX_RUBRIC:
        raise ExpectError("too_many_criteria")
    for value in values:
        if not value.strip():
            raise ExpectError("empty_criterion")
        if len(value) > MAX_STATE_CHARS:
            raise ExpectError("criterion_too_long")
    return tuple(values)


def _source(raw: Any) -> dict | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping) or len(raw) != 1:
        raise ExpectError("invalid_expected_source")
    ((kind, value),) = raw.items()
    if kind not in SOURCE_KINDS or not str(value or "").strip():
        raise ExpectError("invalid_expected_source")
    return {kind: str(value)}


def parse_expect(raw: Mapping) -> CheckExpect:
    if not isinstance(raw, Mapping):
        raise ExpectError("not_an_object")
    if set(raw) - set(EXPECT_KEYS):
        raise ExpectError("unknown_key")
    expect = CheckExpect(
        must_contain=_literals(raw.get("must_contain")),
        must_not_contain=_literals(raw.get("must_not_contain")),
        tables=_ids(raw.get("tables")),
        metrics=_ids(raw.get("metrics")),
        expected_source=_source(raw.get("expected_source")),
        must_state=_state(raw.get("must_state")),
        rubric=_rubric(raw.get("rubric")),
    )
    if not expect.must_contain and not expect.must_not_contain and not expect.must_state and not expect.rubric:
        raise ExpectError("answer_expectation_required")
    return expect


def expect_to_json(expect: CheckExpect) -> dict:
    block: dict[str, Any] = {
        "must_contain": list(expect.must_contain),
        "must_not_contain": list(expect.must_not_contain),
        "tables": list(expect.tables),
        "metrics": list(expect.metrics),
        "expected_source": dict(expect.expected_source) if expect.expected_source else None,
    }
    if expect.must_state:
        block["must_state"] = expect.must_state
    if expect.rubric:
        block["rubric"] = list(expect.rubric)
    return block


def to_benchmark_expect(expect: CheckExpect, *, lesson_id: str | None = None) -> dict:
    block = expect_to_json(expect)
    source = expect.expected_source or {}
    if "memory_item" in source:
        block["expected_source"] = {BENCHMARK_ITEM_KEY: lesson_id or source["memory_item"]}
    return block
