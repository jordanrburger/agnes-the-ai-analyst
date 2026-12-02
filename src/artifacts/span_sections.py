from __future__ import annotations

import logging
from typing import Any

from src.artifacts.errors import ArtifactError
from src.artifacts.sections import OK

log = logging.getLogger(__name__)

_HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_TYPOGRAPHY = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "--",
        "\u2014": "---",
        "\u2026": "...",
        "\u00a9": "(c)",
        "\u00ae": "(r)",
        "\u2122": "(tm)",
        "\u00b1": "+-",
    }
)


def heading_key(text: str) -> str:
    return " ".join(text.translate(_TYPOGRAPHY).split())


def _aligned(found: list[tuple[int, str]], rows: list[dict]) -> bool:
    return len(found) == len(rows) and all(
        level == int(row["level"]) and heading_key(text) == heading_key(row.get("plain") or "")
        for (level, text), row in zip(found, rows, strict=True)
    )


def _preamble(rows: list[dict]) -> str | None:
    return next((str(row["id"]) for row in rows if int(row["level"]) == 0), None)


def html_sections(document: str, scan: Any, rows: list[dict] | None) -> dict[int, str | None]:
    if not rows or scan.uncounted_headings:
        return {}
    texts: dict[int, str] = {}
    for node in scan.nodes:
        if node.heading is None:
            continue
        if node.heading not in texts:
            texts[node.heading] = node.decoded
        else:
            texts[node.heading] += (" " if node.break_before else "") + node.decoded
    order = list(scan.headings)
    levels = [document[key + 2 : key + 3] for key in order]
    if not all(level and level in "123456" for level in levels):
        return {}
    headed = [row for row in rows if int(row["level"]) > 0]
    found = [(int(level), texts.get(key, "")) for level, key in zip(levels, order, strict=True)]
    if not _aligned(found, headed):
        return {}
    by_key = {key: str(row["id"]) for key, row in zip(order, headed, strict=True)}
    if any(node.heading is not None and node.heading not in by_key for node in scan.nodes):
        return {}
    current = _preamble(rows)
    passed = 0
    out: dict[int, str | None] = {}
    for node in scan.nodes:
        while passed < len(order) and order[passed] < node.source_start:
            current = by_key[order[passed]]
            passed += 1
        out[node.index] = current
    return out


def _content_rows(rows: list[dict], leading: int, trailing: int) -> list[dict] | None:
    headed = [row for row in rows if int(row["level"]) > 0]
    if leading + trailing > len(headed):
        return None
    if leading and int(headed[0]["level"]) != 1:
        return None
    tail = headed[len(headed) - trailing :] if trailing else []
    if tail and (int(tail[0]["level"]) != 2 or any(int(row["level"]) != 3 for row in tail[1:])):
        return None
    return headed[leading : len(headed) - trailing]


def _heading_text(node: Any) -> str:
    from src.artifacts.composed_content import Text

    if isinstance(node, Text):
        return node.value
    if node.tag == "br":
        return " "
    return "".join(_heading_text(child) for child in node.children)


def composed_sections(root: Any, rows: list[dict] | None, leading: int, trailing: int) -> dict[str, str | None]:
    from src.artifacts.composed_content import BLOCK_TAGS, Text, walk

    if not rows:
        return {}
    headed = _content_rows(rows, leading, trailing)
    if headed is None:
        return {}
    headings = [element for element in walk(root) if element.tag in _HEADING_TAGS]
    found = [(int(element.tag[1]), _heading_text(element)) for element in headings]
    if not _aligned(found, headed):
        return {}
    by_element = {id(element): str(row["id"]) for element, row in zip(headings, headed, strict=True)}
    out: dict[str, str | None] = {}
    current = _preamble(rows)

    def visit(node: Any) -> set[str | None]:
        nonlocal current
        seen: set[str | None] = set()
        for child in node.children:
            if isinstance(child, Text):
                if child.value.strip():
                    seen.add(current)
                continue
            if id(child) in by_element:
                current = by_element[id(child)]
            start = current
            inner = visit(child)
            if child.tag not in BLOCK_TAGS:
                seen |= inner
                continue
            covered = inner or {start}
            block_id = child.get("id")
            if block_id:
                out[block_id] = next(iter(covered)) if len(covered) == 1 else None
            seen |= covered
        return seen

    visit(root)
    return out


def section_rows(artifacts: Any, actor: Any, artifact: dict, version: int, kind: str) -> list[dict] | None:
    from sqlalchemy.exc import SQLAlchemyError

    from src.artifacts.pages import PageRef, home_page_id
    from src.artifacts.section_access import may_address_sections
    from src.artifacts.section_edit import lookup_maps

    page_id = home_page_id(str(artifact["id"]))
    if not may_address_sections(artifacts, actor, artifact, PageRef("home", page_id, None)):
        return None
    try:
        found = lookup_maps([(page_id, version)]).get((page_id, version))
    except (ArtifactError, SQLAlchemyError):
        log.warning("artifacts: no section map for v%s of %s", version, artifact["id"], exc_info=True)
        return None
    if found is None or found["status"] != OK or found.get("source_kind") != kind:
        return None
    return list(found["sections"])
