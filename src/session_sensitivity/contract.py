from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Literal, Protocol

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


class Provider(Protocol):
    name: str

    def rate(
        self,
        *,
        content_id: str,
        source: str,
        events: list[SessionEvent],
        raw_lines: list[str],
        previous: list[ChunkRecord],
    ) -> Rating: ...


def error_rating(reason: str) -> Rating:
    return Rating(status="error", error=reason)


def _chunk_payload(chunk: ChunkRecord) -> dict:
    return {"index": chunk.index, "sha256": chunk.sha256, "chars": chunk.chars, "details": chunk.details}


def build_request(
    *,
    content_id: str,
    source: str,
    events: list[SessionEvent],
    raw_lines: list[str],
    previous: list[ChunkRecord],
) -> dict:
    return {
        "contract_version": CONTRACT_VERSION,
        "content_type": CONTENT_TYPE,
        "content_id": content_id,
        "source": source,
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
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _parse_categories(raw: object) -> dict[str, CategoryResult] | str:
    if not isinstance(raw, dict):
        return "categories is not an object"
    parsed: dict[str, CategoryResult] = {}
    for name, entry in raw.items():
        if not isinstance(name, str) or not name or not isinstance(entry, dict):
            return "a category is malformed"
        score = entry.get("score")
        decision = entry.get("decision")
        if not _is_number(score) or not 0 <= score <= 100:
            return f"category {name} has no score between 0 and 100"
        if decision not in ("yes", "no"):
            return f"category {name} has no yes or no decision"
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
        if not _is_int(index) or not isinstance(digest, str) or not digest or not _is_int(chars):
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
        reason = payload.get("error")
        return error_rating(reason[:200] if isinstance(reason, str) and reason else "provider reported an error")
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
