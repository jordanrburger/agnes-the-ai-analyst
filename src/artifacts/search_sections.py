from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from src.ingest.chunking import chunk_text
from src.ingest.text_extract import ExtractResult

WINDOW_CHARS = 3200
WINDOW_OVERLAP = 400
MAX_SECTIONS = 200
HEADING_SEPARATOR = " > "
DECISIONS_HEADING = "Decisions"
SECTION = "section"
FALLBACK = "fallback"
DECISIONS = "decisions"
PAGE_DESCRIPTION = "page_description"

_HEADING = re.compile(r"^(#{1,3})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")


@dataclass(frozen=True)
class Section:
    page_id: str
    ordinal: int
    heading_path: str
    text: str
    origin: str = FALLBACK
    section_id: str | None = None
    section_sha256: str | None = None
    parser_version: int | None = None


def _heading_blocks(markdown: str) -> list[tuple[str, str]]:
    blocks: list[tuple[str, str]] = []
    path: list[tuple[int, str]] = []
    current: list[str] = []
    fence: tuple[str, int] | None = None

    def flush() -> None:
        body = "\n".join(current).strip()
        if body:
            blocks.append((HEADING_SEPARATOR.join(name for _, name in path), body))
        current.clear()

    for line in markdown.splitlines():
        marker = _FENCE.match(line)
        if marker:
            run = marker.group(1)
            if fence is None:
                fence = (run[0], len(run))
                current.append(line)
                continue
            if run[0] == fence[0] and len(run) >= fence[1] and not line.strip().lstrip(run[0]):
                fence = None
                current.append(line)
                continue
        heading = None if fence else _HEADING.match(line)
        if heading is None:
            current.append(line)
            continue
        flush()
        level = len(heading.group(1))
        while path and path[-1][0] >= level:
            path.pop()
        path.append((level, heading.group(2).strip()))
    flush()
    return blocks


def _windows(title: str, heading: str, body: str) -> list[tuple[str, str]]:
    source = ExtractResult(full_text="", elements=[(heading or None, body)])
    out: list[tuple[str, str]] = []
    for chunk in chunk_text(source, target_chars=WINDOW_CHARS, overlap_chars=WINDOW_OVERLAP):
        path = chunk.section_path or ""
        prefix = HEADING_SEPARATOR.join(part for part in ((title or "").strip(), path) if part)
        out.append((path, f"{prefix}\n\n{chunk.text}" if prefix else chunk.text))
    return out


def split_sections(
    title: str,
    *,
    markdown: str | None = None,
    text: str | None = None,
    decisions: str | None = None,
    page_id: str = "",
    max_sections: int = MAX_SECTIONS,
    start: int = 0,
    origin: str = FALLBACK,
) -> list[Section]:
    if markdown and markdown.strip():
        blocks = [(heading, body, origin) for heading, body in _heading_blocks(markdown)]
    elif text and text.strip():
        blocks = [("", text, origin)]
    else:
        blocks = []
    if decisions and decisions.strip():
        blocks.append((DECISIONS_HEADING, decisions, DECISIONS))
    out: list[Section] = []
    for heading, body, kind in blocks:
        for path, window in _windows(title, heading, body):
            if len(out) >= max_sections:
                return out
            out.append(Section(page_id=page_id, ordinal=start + len(out), heading_path=path, text=window, origin=kind))
    return out


def _heading_path(entry: Mapping, by_id: Mapping[str, Mapping]) -> str:
    parts: list[str] = []
    seen: set[str] = set()
    current: Mapping | None = entry
    while current is not None and current["id"] not in seen:
        seen.add(current["id"])
        name = str(current.get("plain") or "").strip()
        if int(current.get("level") or 0) > 0 and name:
            parts.append(name)
        current = by_id.get(current.get("parent_id") or "")
    return HEADING_SEPARATOR.join(reversed(parts))


def map_windows(
    title: str,
    source: str,
    entries: Sequence[Mapping],
    *,
    parser_version: int,
    page_id: str = "",
    start: int = 0,
    limit: int = MAX_SECTIONS,
) -> list[Section]:
    by_id = {str(entry["id"]): entry for entry in entries}
    out: list[Section] = []
    for index, entry in enumerate(entries):
        end = int(entry["end"])
        following = entries[index + 1] if index + 1 < len(entries) else None
        if following is not None and following.get("parent_id") == entry["id"]:
            end = int(following["start"])
        own = source[int(entry["heading_end"]) : end].strip()
        if not own:
            continue
        for path, window in _windows(title, _heading_path(entry, by_id), own):
            if len(out) >= limit:
                return out
            out.append(
                Section(
                    page_id=page_id,
                    ordinal=start + len(out),
                    heading_path=path,
                    text=window,
                    origin=SECTION,
                    section_id=str(entry["id"]),
                    section_sha256=str(entry["sha256"]),
                    parser_version=int(parser_version),
                )
            )
    return out


def section_body(section_text: str, heading_path: str, title: str) -> str:
    prefix = HEADING_SEPARATOR.join(part for part in ((title or "").strip(), heading_path) if part)
    if prefix and section_text.startswith(prefix + "\n\n"):
        return section_text[len(prefix) + 2 :]
    return section_text
