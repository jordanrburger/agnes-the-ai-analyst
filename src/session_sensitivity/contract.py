from __future__ import annotations

import math
from collections.abc import Callable, Hashable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Protocol

if TYPE_CHECKING:
    # Annotation only: a runtime import closes a cycle through app.instance_config and src.store_guardrails.
    from src.session_sensitivity.events import SessionEvent

CONTRACT_VERSION = 1
CONTENT_TYPE = "session"


@dataclass(frozen=True)
class CategoryResult:
    score: float
    decision: Literal["yes", "no"]


@dataclass(frozen=True)
class ChunkRecord:
    index: int
    sha256: str
    chars: int
    details: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Rating:
    status: Literal["ok", "error"]
    error: str | None = None
    covered_through_key: str | None = None
    categories: dict[str, CategoryResult] = field(default_factory=dict)
    extras: dict = field(default_factory=dict)
    versions: dict = field(default_factory=dict)
    chunks: list[ChunkRecord] = field(default_factory=list)


def _ignore(_index: int, _value: Any) -> None:
    return None


@dataclass(frozen=True)
class RatingPlan:
    tasks: list[Callable[[], Any]]
    finish: Callable[[list[Any]], Rating]
    answered: Callable[[int, Any], None] = _ignore
    keys: list[Hashable] = field(default_factory=list)

    def key(self, index: int) -> Hashable | None:
        return self.keys[index] if index < len(self.keys) else None


class Provider(Protocol):
    name: str

    def plan(
        self,
        *,
        content_id: str,
        source: str,
        events: list[SessionEvent],
        raw_lines: list[str],
        previous: list[ChunkRecord],
        origin: str | None = None,
    ) -> RatingPlan: ...

    def rate(
        self,
        *,
        content_id: str,
        source: str,
        events: list[SessionEvent],
        raw_lines: list[str],
        previous: list[ChunkRecord],
        origin: str | None = None,
    ) -> Rating: ...


def error_rating(reason: str) -> Rating:
    return Rating(status="error", error=reason)


def failed_plan(reason: str) -> RatingPlan:
    return RatingPlan(tasks=[], finish=lambda _results: error_rating(reason))


def one_call(call: Callable[[], Rating]) -> RatingPlan:
    def finish(results: list[Any]) -> Rating:
        answer = results[0] if results else None
        return answer if isinstance(answer, Rating) else error_rating("provider call did not finish")

    return RatingPlan(tasks=[call], finish=finish)


def run_plan(plan: RatingPlan) -> Rating:
    results: list[Any] = [None] * len(plan.tasks)
    for index, task in enumerate(plan.tasks):
        try:
            results[index] = task()
        except Exception:
            break
        try:
            plan.answered(index, results[index])
        except Exception:
            pass
    return plan.finish(results)


def _chunk_payload(chunk: ChunkRecord) -> dict:
    return {"index": chunk.index, "sha256": chunk.sha256, "chars": chunk.chars, "details": chunk.details}


def build_request(
    *,
    content_id: str,
    source: str,
    events: list[SessionEvent],
    raw_lines: list[str],
    previous: list[ChunkRecord],
    origin: str | None = None,
) -> dict:
    return {
        "contract_version": CONTRACT_VERSION,
        "content_type": CONTENT_TYPE,
        "content_id": content_id,
        "source": source,
        "origin": origin,
        "events": [
            {
                "position": position,
                "key": event.key,
                "role": event.role,
                "text": event.text,
                "at": event.at.isoformat() if event.at is not None else None,
            }
            for position, event in enumerate(events)
        ],
        "raw_lines": list(raw_lines),
        "previous": {"chunks": [_chunk_payload(chunk) for chunk in previous]},
    }


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def _parse_categories(raw: object) -> dict[str, CategoryResult] | str:
    if not isinstance(raw, dict):
        return "categories is not an object"
    parsed: dict[str, CategoryResult] = {}
    for name, entry in raw.items():
        if not isinstance(name, str) or not name or not isinstance(entry, dict):
            return "invalid category answer"
        score = entry.get("score")
        decision = entry.get("decision")
        if not _is_number(score) or not 0 <= score <= 100:
            return "invalid category answer"
        if decision not in ("yes", "no"):
            return "invalid category answer"
        parsed[name] = CategoryResult(score=float(score), decision=decision)
    return parsed


def _parse_chunks(raw: object) -> list[ChunkRecord] | str:
    if not isinstance(raw, list):
        return "chunks is not a list"
    parsed: list[ChunkRecord] = []
    for entry in raw:
        if not isinstance(entry, dict):
            return "a chunk is malformed"
        index, digest, chars, details = (
            entry.get("index"),
            entry.get("sha256"),
            entry.get("chars"),
            entry.get("details"),
        )
        if (
            not _is_int(index)
            or not isinstance(digest, str)
            or not digest
            or not _is_int(chars)
            or index < 0
            or chars < 0
        ):
            return "a chunk is malformed"
        if details is None:
            details = {}
        if not isinstance(details, dict):
            return "a chunk's details is not an object"
        parsed.append(ChunkRecord(index=index, sha256=digest, chars=chars, details=details))
    return parsed


def validate_response(payload: object, events: list[SessionEvent]) -> Rating:
    if not isinstance(payload, dict):
        return error_rating("response is not an object")
    if payload.get("status") != "ok":
        return error_rating("provider reported an error")
    position = payload.get("covered_through_position")
    if not _is_int(position) or not 0 <= position < len(events):
        return error_rating("covered_through_position is outside the events sent")
    categories = _parse_categories(payload.get("categories"))
    if isinstance(categories, str):
        return error_rating(categories)
    extras = payload.get("extras", {})
    if not isinstance(extras, dict):
        return error_rating("extras is not an object")
    versions = payload.get("versions", {})
    if not isinstance(versions, dict):
        return error_rating("versions is not an object")
    chunks = _parse_chunks(payload.get("chunks", []))
    if isinstance(chunks, str):
        return error_rating(chunks)
    return Rating(
        status="ok",
        error=None,
        covered_through_key=events[position].key,
        categories=categories,
        extras=extras,
        versions=versions,
        chunks=chunks,
    )
