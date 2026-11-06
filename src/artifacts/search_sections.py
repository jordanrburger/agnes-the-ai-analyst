from __future__ import annotations

import re
from dataclasses import dataclass

from src.ingest.chunking import chunk_text
from src.ingest.text_extract import ExtractResult

WINDOW_CHARS = 3200
WINDOW_OVERLAP = 400
MAX_SECTIONS = 200
HEADING_SEPARATOR = " > "
DECISIONS_HEADING = "Decisions"

_HEADING = re.compile(r"^(#{1,3})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")


@dataclass(frozen=True)
class Section:
    page_id: str
    ordinal: int
    heading_path: str
    text: str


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


def split_sections(
    title: str,
    *,
    markdown: str | None = None,
    text: str | None = None,
    decisions: str | None = None,
    page_id: str = "",
    max_sections: int = MAX_SECTIONS,
) -> list[Section]:
    if markdown and markdown.strip():
        blocks = _heading_blocks(markdown)
    elif text and text.strip():
        blocks = [("", text)]
    else:
        blocks = []
    if decisions and decisions.strip():
        blocks.append((DECISIONS_HEADING, decisions))
    title = (title or "").strip()
    out: list[Section] = []
    source = ExtractResult(full_text="", elements=[(heading or None, body) for heading, body in blocks])
    for chunk in chunk_text(source, target_chars=WINDOW_CHARS, overlap_chars=WINDOW_OVERLAP):
        if len(out) >= max_sections:
            break
        heading = chunk.section_path or ""
        prefix = HEADING_SEPARATOR.join(part for part in (title, heading) if part)
        body = f"{prefix}\n\n{chunk.text}" if prefix else chunk.text
        out.append(Section(page_id=page_id, ordinal=len(out), heading_path=heading, text=body))
    return out


def section_body(section_text: str, heading_path: str, title: str) -> str:
    prefix = HEADING_SEPARATOR.join(part for part in ((title or "").strip(), heading_path) if part)
    if prefix and section_text.startswith(prefix + "\n\n"):
        return section_text[len(prefix) + 2 :]
    return section_text
