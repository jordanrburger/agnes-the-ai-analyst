from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any

from src.artifacts.errors import ArtifactError

PARSER_VERSION = 2
OK = "ok"
NO_SOURCE = "no_source"
TOO_MANY = "too_many"
MARKDOWN = "markdown"
HTML_COMPANION = "html_companion"
COMPOSED_READING = "composed_reading"
SOURCE_KINDS = (MARKDOWN, HTML_COMPANION, COMPOSED_READING)
_LINE_BREAK = re.compile(r"\r\n|\r|\n")


@dataclass(frozen=True)
class Section:
    ordinal: int
    level: int
    heading: str
    start: int
    end: int
    heading_end: int
    parent: int | None
    sha256: str
    content_sha256: str
    size: int
    plain: str = ""


@dataclass(frozen=True)
class Outline:
    status: str
    source_sha256: str | None
    section_count: int
    sections: tuple[Section, ...]
    source_kind: str | None = None
    settings: dict | None = None


@dataclass(frozen=True)
class SectionHint:
    section_id: str
    ordinal: int
    settings: dict | None = None


def max_sections() -> int:
    from app.instance_config import artifacts_limits

    return max(1, int(artifacts_limits()["max_sections_per_revision"]))


def current_settings() -> dict:
    from app.switches import switch_value

    return {"math": bool(switch_value("artifact_web_editor"))}


def source_kind(source_type: str | None, has_source: bool, composed: bool = False) -> str | None:
    if not has_source:
        return None
    if source_type == "markdown":
        return MARKDOWN
    if source_type == "html":
        return COMPOSED_READING if composed else HTML_COMPANION
    return None


def effective(row: dict | None) -> dict | None:
    if row is None or row.get("parser_version") != PARSER_VERSION:
        return None
    limit = max_sections()
    if row["status"] == TOO_MANY and int(row["section_count"]) <= limit:
        return None
    if row["status"] == OK and int(row["section_count"]) > limit:
        return {**row, "status": TOO_MANY, "sections": []}
    return row


def section_id(page_id: str, revision: int, ordinal: int) -> str:
    return "sec_" + hashlib.sha256(f"{page_id}:{revision}:{ordinal}".encode()).hexdigest()[:16]


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _line_starts(text: str) -> list[int]:
    starts = [0]
    starts.extend(match.end() for match in _LINE_BREAK.finditer(text))
    return starts


def _parser(settings: dict) -> Any:
    from src.artifacts.builder import make_markdown

    return make_markdown(math=bool(settings.get("math")))


_PLAIN_TOKENS = frozenset({"text", "code_inline", "math_inline", "math_display"})


def _plain(inline: Any) -> str:
    if inline is None or inline.type != "inline":
        return ""
    parts: list[str] = []
    for child in inline.children or []:
        if child.type in _PLAIN_TOKENS:
            parts.append(child.content)
        elif child.type in ("softbreak", "hardbreak"):
            parts.append(" ")
    return " ".join("".join(parts).split())


Span = tuple[int, str, int, int, str]


def _headings(text: str, settings: dict) -> list[Span]:
    starts = _line_starts(text)

    def offset(line: int) -> int:
        return starts[line] if line < len(starts) else len(text)

    tokens = _parser(settings).parse(text, {})
    found: list[Span] = []
    for index, token in enumerate(tokens):
        if token.type != "heading_open" or token.level != 0 or token.map is None:
            continue
        inline = tokens[index + 1] if index + 1 < len(tokens) else None
        heading = inline.content if inline is not None and inline.type == "inline" else ""
        found.append((int(token.tag[1:]), heading, offset(token.map[0]), offset(token.map[1]), _plain(inline)))
    return found


def scan(text: str, settings: dict) -> list[Span]:
    headings = _headings(text, settings)
    first = headings[0][2] if headings else len(text)
    spans: list[Span] = []
    if text[:first].strip():
        spans.append((0, "", 0, 0, ""))
    spans.extend(headings)
    return spans


def build(text: str, spans: list[Span]) -> list[Section]:
    count = len(spans)
    ends = [len(text)] * count
    parents: list[int | None] = [None] * count
    open_headings: list[int] = []
    for ordinal, (level, _, start, _, _) in enumerate(spans):
        if level == 0:
            if ordinal + 1 < count:
                ends[ordinal] = spans[ordinal + 1][2]
            continue
        while open_headings and spans[open_headings[-1]][0] >= level:
            ends[open_headings.pop()] = start
        parents[ordinal] = open_headings[-1] if open_headings else None
        open_headings.append(ordinal)
    sections: list[Section] = []
    for ordinal, (level, heading, start, heading_end, plain) in enumerate(spans):
        end = ends[ordinal]
        body_start = heading_end if level > 0 else start
        body = text[start:end]
        sections.append(
            Section(
                ordinal=ordinal,
                level=level,
                heading=heading,
                start=start,
                end=end,
                heading_end=body_start,
                parent=parents[ordinal],
                sha256=_digest(body),
                content_sha256=_digest(text[body_start:end]),
                size=len(body.encode("utf-8")),
                plain=plain,
            )
        )
    return sections


def parse(text: str, settings: dict) -> list[Section]:
    return build(text, scan(text, settings))


def outline_of(source: bytes | None, kind: str | None, settings: dict) -> Outline:
    if source is None or kind not in SOURCE_KINDS:
        return Outline(NO_SOURCE, None, 0, (), None, settings)
    digest = hashlib.sha256(source).hexdigest()
    try:
        text = source.decode("utf-8")
    except UnicodeDecodeError:
        return Outline(NO_SOURCE, digest, 0, (), kind, settings)
    spans = scan(text, settings)
    if len(spans) > max_sections():
        return Outline(TOO_MANY, digest, len(spans), (), kind, settings)
    sections = build(text, spans)
    return Outline(OK, digest, len(sections), tuple(sections), kind, settings)


def lazy_ids(sections: tuple[Section, ...] | list[Section], page_id: str) -> list[str]:
    paths: list[tuple[str, ...]] = []
    seen: Counter = Counter()
    ids: list[str] = []
    for section in sections:
        parent = paths[section.parent] if section.parent is not None else ()
        path = (*parent, section.heading)
        paths.append(path)
        occurrence = seen[path]
        seen[path] += 1
        material = json.dumps([page_id, "lazy", list(path), occurrence])
        ids.append("sec_" + hashlib.sha256(material.encode()).hexdigest()[:16])
    return ids


def reconcile(
    sections: tuple[Section, ...] | list[Section],
    base: list[dict],
    forced: dict[int, str],
    page_id: str,
    revision: int,
    lazy: bool = False,
) -> list[str]:
    ids: list[str | None] = [None] * len(sections)
    used: set[str] = set()
    for ordinal, known in forced.items():
        ids[ordinal] = known
        used.add(known)
    free = [row for row in base if row["id"] not in used]

    by_hash: dict[str, list[dict]] = defaultdict(list)
    for row in free:
        by_hash[row["sha256"]].append(row)
    wanted: dict[str, list[int]] = defaultdict(list)
    for index, section in enumerate(sections):
        if ids[index] is None:
            wanted[section.sha256].append(index)
    for digest, indexes in wanted.items():
        rows = by_hash.get(digest, [])
        if len(rows) == 1 and len(indexes) == 1:
            ids[indexes[0]] = rows[0]["id"]
            used.add(rows[0]["id"])

    free = [row for row in base if row["id"] not in used]
    base_keys: Counter = Counter((row["parent_id"], row["heading"], row["level"]) for row in free)
    base_rows = {(row["parent_id"], row["heading"], row["level"]): row for row in free}
    new_keys: Counter = Counter(
        (section.parent, section.heading, section.level) for index, section in enumerate(sections) if ids[index] is None
    )
    for index, section in enumerate(sections):
        if ids[index] is not None:
            continue
        if section.parent is not None and ids[section.parent] is None:
            continue
        parent_id = ids[section.parent] if section.parent is not None else None
        key = (section.parent, section.heading, section.level)
        lookup = (parent_id, section.heading, section.level)
        if new_keys[key] == 1 and base_keys[lookup] == 1 and base_rows[lookup]["id"] not in used:
            ids[index] = base_rows[lookup]["id"]
            used.add(ids[index])

    free = [row for row in base if row["id"] not in used]
    base_content: dict[tuple[str, int], list[dict]] = defaultdict(list)
    for row in free:
        if row["size"] > 0 and row["content_sha256"] != _EMPTY:
            base_content[(row["content_sha256"], row["level"])].append(row)
    new_content: dict[tuple[str, int], list[int]] = defaultdict(list)
    for index, section in enumerate(sections):
        if ids[index] is None and section.content_sha256 != _EMPTY:
            new_content[(section.content_sha256, section.level)].append(index)
    for key, indexes in new_content.items():
        rows = base_content.get(key, [])
        if len(indexes) == 1 and len(rows) == 1:
            ids[indexes[0]] = rows[0]["id"]
            used.add(rows[0]["id"])

    fresh = lazy_ids(sections, page_id) if lazy else None
    taken = {known for known in ids if known is not None}
    result: list[str] = []
    for index, known in enumerate(ids):
        if known is None:
            known = (
                fresh[index]
                if fresh is not None and fresh[index] not in taken
                else section_id(page_id, revision, index)
            )
            taken.add(known)
        result.append(known)
    if len(set(result)) != len(result):
        raise ArtifactError("section_identity_broken", 500, "Section identifiers collided")
    return result


_EMPTY = _digest("")


def rows_of(sections: tuple[Section, ...] | list[Section], ids: list[str]) -> list[dict]:
    return [
        {
            "id": ids[section.ordinal],
            "ordinal": section.ordinal,
            "level": section.level,
            "heading": section.heading,
            "plain": section.plain,
            "parent_id": ids[section.parent] if section.parent is not None else None,
            "start": section.start,
            "end": section.end,
            "heading_end": section.heading_end,
            "size": section.size,
            "sha256": section.sha256,
            "content_sha256": section.content_sha256,
        }
        for section in sections
    ]


def build_rows(
    outline: Outline,
    base: list[dict],
    hint: SectionHint | None,
    page_id: str,
    revision: int,
    lazy: bool = False,
) -> list[dict]:
    if outline.status != OK:
        return []
    forced = {hint.ordinal: hint.section_id} if hint is not None and hint.ordinal < len(outline.sections) else {}
    return rows_of(outline.sections, reconcile(outline.sections, base, forced, page_id, revision, lazy))


def line_ending_at(text: str, start: int, end: int) -> str:
    chunk = text[start:end]
    for ending in ("\r\n", "\n", "\r"):
        if chunk.endswith(ending):
            return ending
    match = _LINE_BREAK.search(text)
    return match.group(0) if match else "\n"


def broken(reason: str) -> ArtifactError:
    return ArtifactError(
        "section_boundary_broken",
        422,
        f"The replacement would break the page structure: {reason}",
        hint="send the whole section, starting with its own heading, with fences closed and no heading of the same or a higher level inside it",
    )


def splice(text: str, rows: list[dict], index: int, markdown: str, settings: dict) -> tuple[str, list[Section]]:
    target = rows[index]
    start, end = int(target["start"]), int(target["end"])
    inserted = markdown
    if end < len(text) and not inserted.endswith(("\n", "\r")):
        inserted += line_ending_at(text, start, end)
    spliced = text[:start] + inserted + text[end:]
    spans = scan(spliced, settings)
    if len(spans) > max_sections():
        raise ArtifactError("section_limit", 409, "The page would exceed the section limit")
    check = build(spliced, spans)
    subtree_end = index + 1
    while subtree_end < len(rows) and rows[subtree_end]["start"] < end:
        subtree_end += 1
    if index >= len(check) or check[index].start != start or check[index].level != target["level"]:
        raise broken("the section no longer starts at its heading")
    if check[index].end != start + len(inserted):
        raise broken("the section no longer ends where the replacement ends")
    sub_count = 1
    while index + sub_count < len(check) and check[index + sub_count].start < start + len(inserted):
        sub_count += 1
    tail = rows[subtree_end:]
    if len(check) - (index + sub_count) != len(tail):
        raise broken("the sections after it changed")
    ancestors = set()
    parent = target["parent_id"]
    by_id = {row["id"]: row for row in rows}
    while parent is not None:
        ancestors.add(parent)
        parent = by_id[parent]["parent_id"]
    for position, old in enumerate(rows[:index]):
        new = check[position]
        if (new.level, new.heading, new.start) != (old["level"], old["heading"], old["start"]):
            raise broken("an earlier section changed")
        if old["id"] not in ancestors and new.sha256 != old["sha256"]:
            raise broken("an earlier section changed")
    for old, new in zip(tail, check[index + sub_count :], strict=True):
        if (new.level, new.heading, new.sha256) != (old["level"], old["heading"], old["sha256"]):
            raise broken("a later section changed")
    return spliced, check
