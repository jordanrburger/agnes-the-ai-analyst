from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa

from src.artifacts import nearby
from src.artifacts.search_sections import HEADING_SEPARATOR, WINDOW_CHARS, WINDOW_OVERLAP, section_body
from src.artifacts.snippet_text import plain_markdown
from src.db_pg import bounded_statements, exceeded_statement_bound

MAX_QUOTE_CHARS = 1000
MIN_QUOTE_LETTERS = 8
MAX_RESULTS = 5
CANDIDATES = 10

OK = "ok"
OTHER_VERSION = "other_version"
NOT_FOUND = "not_found"
AMBIGUOUS = "ambiguous"
DUPLICATE_HEADING = "duplicate_heading"
TOO_SHORT = "too_short"

OTHER_VERSION_REASON = "Similar sections are available for the current version of this document only."
NOT_FOUND_REASON = "The selected text is not in the indexed text of this document."
AMBIGUOUS_REASON = "The selected text appears in more than one section; select a longer passage."
DUPLICATE_HEADING_REASON = "Another section of this document has the same heading, so this one cannot be compared."
TOO_SHORT_REASON = "Select a longer passage to look for similar sections."


class PassageRefused(Exception):
    def __init__(self, status: str, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


@dataclass(frozen=True)
class Located:
    heading: str
    spans: bool


@dataclass(frozen=True)
class _Section:
    heading: str
    start: int
    end: int


def letters(text: str) -> str:
    return "".join(ch for ch in text.casefold() if ch.isalnum())


def _continues(previous: str, current: str) -> bool:
    return len(previous) == WINDOW_CHARS and current.startswith(previous[WINDOW_CHARS - WINDOW_OVERLAP :])


def _document(rows: Sequence[Mapping[str, Any]], title: str) -> tuple[str, list[_Section]]:
    ordered = sorted((r for r in rows if not r.get("page_id")), key=lambda r: int(r["ordinal"]))
    parts: list[tuple[str, list[str]]] = []
    last: tuple[str, int, str] | None = None
    for row in ordered:
        heading = str(row.get("heading_path") or "")
        ordinal = int(row["ordinal"])
        body = section_body(str(row.get("text") or ""), heading, title)
        if last is not None and last[0] == heading and last[1] == ordinal - 1 and _continues(last[2], body):
            parts[-1][1].append(body[WINDOW_OVERLAP:])
        else:
            parts.append((heading, [body]))
        last = (heading, ordinal, body)
    previous: list[str] = []
    stream: list[str] = []
    sections: list[_Section] = []
    at = 0
    for heading, bodies in parts:
        names = heading.split(HEADING_SEPARATOR) if heading else []
        same = 0
        while same < min(len(names), len(previous)) and names[same] == previous[same]:
            same += 1
        if names and same == len(names):
            same = len(names) - 1
        lead = names[same:]
        previous = names
        text = letters(" ".join(lead) + " " + plain_markdown("".join(bodies), None))
        stream.append(text)
        sections.append(_Section(heading=heading, start=at, end=at + len(text)))
        at += len(text)
    return "".join(stream), sections


def _owner(sections: Sequence[_Section], offset: int) -> int:
    for index, section in enumerate(sections):
        if section.start <= offset < section.end:
            return index
    return -1


def locate_section(rows: Sequence[Mapping[str, Any]], title: str, quote: str) -> Located:
    wanted = letters(quote)
    if len(wanted) < MIN_QUOTE_LETTERS:
        raise PassageRefused(TOO_SHORT, TOO_SHORT_REASON)
    stream, sections = _document(rows, title)
    hits: list[int] = []
    at = stream.find(wanted)
    while at >= 0:
        hits.append(at)
        at = stream.find(wanted, at + 1)
    if not hits:
        raise PassageRefused(NOT_FOUND, NOT_FOUND_REASON)
    if len(hits) > 1:
        raise PassageRefused(AMBIGUOUS, AMBIGUOUS_REASON)
    first = _owner(sections, hits[0])
    last = _owner(sections, hits[0] + len(wanted) - 1)
    if first < 0:
        raise PassageRefused(NOT_FOUND, NOT_FOUND_REASON)
    heading = sections[first].heading
    if sum(1 for section in sections if section.heading == heading) > 1:
        raise PassageRefused(DUPLICATE_HEADING, DUPLICATE_HEADING_REASON)
    return Located(heading=heading, spans=last != first)


def _grouped(data: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for item in data:
        artifact_id = str(item["artifact_id"])
        if artifact_id in seen or not item.get("pairs"):
            continue
        seen.add(artifact_id)
        pair = item["pairs"][0]
        out.append(
            {
                "artifact_id": artifact_id,
                "page_id": pair.get("page_id"),
                "title": str(item.get("title") or ""),
                "page_title": item.get("page_title"),
                "heading": str(pair.get("heading") or ""),
                "snippet": str(pair.get("snippet") or ""),
                "score": item.get("score"),
            }
        )
        if len(out) >= MAX_RESULTS:
            break
    return out


def _answer(status: str, reason: str | None, source: Located | None = None, data: list | None = None) -> dict:
    return {
        "status": status,
        "reason": reason,
        "source": {"heading": source.heading, "spans": source.spans} if source is not None else None,
        "data": data or [],
    }


def _source_state(repo: Any, artifact: Mapping[str, Any], pages_on: bool) -> dict[str, Any]:
    config = nearby.embeddings_config()
    if config is None:
        raise PassageRefused(nearby.NOT_CONFIGURED, "No embedding model is configured on this instance.")
    if artifact.get("status") == "trashed":
        raise PassageRefused(nearby.NOT_INDEXABLE, "A trashed artifact is not indexed.")
    with bounded_statements(nearby.deadline_ms()):
        state = repo.nearby_source(
            artifact["id"],
            fingerprint=config.fingerprint,
            dimensions=int(config.dimensions),
            pages=pages_on,
            page_id=None,
        )
    if not state.get("fresh"):
        if state.get("other_model"):
            raise PassageRefused(
                nearby.MODEL_CHANGED,
                "The artifact was indexed with another embedding model and waits to be indexed again.",
            )
        raise PassageRefused(
            nearby.PENDING, "The artifact is not indexed in its current version yet; try again in a few minutes."
        )
    return state


def find_similar(
    repo: Any,
    sections: Any,
    *,
    uid: str,
    scope: dict[str, Any],
    artifact: dict[str, Any],
    quote: str,
    revision: int,
    pages_on: bool,
) -> dict[str, Any]:
    if artifact.get("head_version") is None or int(revision) != int(artifact["head_version"]):
        return _answer(OTHER_VERSION, OTHER_VERSION_REASON)
    try:
        state = _source_state(repo, artifact, pages_on)
        located = locate_section(state["rows"], str(state.get("title") or ""), quote[:MAX_QUOTE_CHARS])
    except PassageRefused as refused:
        return _answer(refused.status, refused.reason)
    except sa.exc.TimeoutError:
        return _answer(nearby.DEADLINE, nearby.DEADLINE_REASON)
    except sa.exc.DBAPIError as exc:
        if not exceeded_statement_bound(exc):
            raise
        return _answer(nearby.DEADLINE, nearby.DEADLINE_REASON)
    try:
        body = nearby.find(
            repo,
            sections,
            uid=uid,
            scope=scope,
            artifact=artifact,
            page_id=None,
            heading=located.heading,
            limit=CANDIDATES,
            pages_on=pages_on,
            source_state=state,
        )
    except nearby.NearbyError as exc:
        return _answer(NOT_FOUND, exc.message, located)
    index = body["index"]
    if index["status"] != nearby.OK:
        return _answer(index["status"], index["reason"], located)
    data = _grouped(body["data"])
    return _answer(OK, None if data else nearby.NOTHING_CLOSE_REASON, located, data)


__all__ = ["Located", "PassageRefused", "find_similar", "letters", "locate_section"]
