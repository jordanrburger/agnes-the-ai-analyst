from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from src.artifacts.errors import ArtifactError

MAX_DEPTH = 30
SWITCH = "confluence_import"


class PageTreeError(ArtifactError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(code, 422, message)


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def require_enabled() -> None:
    if not enabled():
        raise ArtifactError("confluence_import_disabled", 404, "The page tree is disabled")


def sibling_key(row: Mapping[str, Any]) -> tuple:
    tree_position = row.get("tree_position")
    return (
        tree_position is None,
        tree_position if tree_position is not None else 0,
        row.get("position") or 0,
        row["created_at"],
        row["id"],
    )


def ordered_children(rows: Iterable[Mapping[str, Any]]) -> dict[str | None, list[str]]:
    groups: dict[str | None, list[Mapping[str, Any]]] = {}
    for row in rows:
        if row.get("trashed_at") is None:
            groups.setdefault(row.get("parent_page_id"), []).append(row)
    return {parent: [r["id"] for r in sorted(items, key=sibling_key)] for parent, items in groups.items()}


def height(children: Mapping[str | None, Sequence[str]], page_id: str) -> int:
    best = 0
    seen = {page_id}
    stack = [(page_id, 0)]
    while stack:
        node, level = stack.pop()
        best = max(best, level)
        for child in children.get(node, ()):
            if child in seen:
                raise PageTreeError("page_tree_cycle", "The page tree contains a cycle")
            seen.add(child)
            stack.append((child, level + 1))
    return best


def check_placement(
    parents: Mapping[str, str | None],
    children: Mapping[str | None, Sequence[str]],
    page_id: str,
    new_parent: str | None,
) -> None:
    depth = 0
    seen: set[str] = set()
    cursor = new_parent
    while cursor is not None:
        if cursor == page_id or cursor in seen:
            raise PageTreeError("page_tree_cycle", "A page cannot be moved under itself or one of its descendants")
        seen.add(cursor)
        depth += 1
        cursor = parents.get(cursor)
    if depth + height(children, page_id) + 1 > MAX_DEPTH:
        raise PageTreeError("page_tree_too_deep", f"The page tree is limited to {MAX_DEPTH} levels")


def depth_first(rows: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    by_id = {r["id"]: r for r in rows}
    groups: dict[str | None, list[Mapping[str, Any]]] = {}
    for row in sorted(rows, key=sibling_key):
        parent = row.get("parent_page_id")
        groups.setdefault(parent if parent in by_id and parent != row["id"] else None, []).append(row)
    out: list[Mapping[str, Any]] = []
    seen: set[str] = set()
    stack = list(reversed(groups.get(None, [])))
    while stack:
        row = stack.pop()
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        out.append(row)
        stack.extend(reversed(groups.get(row["id"], [])))
    out.extend(r for r in rows if r["id"] not in seen)
    return out


def exportable_parents(pages: Sequence[Mapping[str, Any]], with_revisions: set[str]) -> dict[str, str]:
    by_id = {p["id"]: p for p in pages}
    kept: dict[str, str] = {}
    for page in pages:
        parent_id = page.get("parent_page_id")
        parent = by_id.get(parent_id) if parent_id is not None else None
        if parent is None or parent_id == page["id"]:
            continue
        if page["id"] not in with_revisions or parent_id not in with_revisions:
            continue
        if page.get("trashed_at") is None and parent.get("trashed_at") is not None:
            continue
        kept[page["id"]] = parent_id
    for start in list(kept):
        walked: list[str] = []
        cursor: str | None = start
        while cursor is not None and cursor in kept and cursor not in walked:
            walked.append(cursor)
            cursor = kept[cursor]
        if cursor is not None and cursor in walked:
            for node in walked[walked.index(cursor) :]:
                kept.pop(node, None)
    return kept


def check_archive_links(
    links: Mapping[str, str],
    trashed: Mapping[str, bool],
    with_revisions: set[str],
    home_id: str,
) -> str | None:
    for child, parent in links.items():
        if child == home_id or parent == home_id:
            return "the home page cannot be in the page tree"
        if parent == child:
            return "a page is its own parent"
        if parent not in trashed:
            return "a page names a parent the archive does not list"
        if parent not in with_revisions:
            return "a page sits under a page without a published revision"
        if not trashed[child] and trashed[parent]:
            return "a live page sits under a trashed page"
    state: dict[str, int] = {}
    depth: dict[str, int] = {}
    for start in links:
        if start in state:
            continue
        path: list[str] = []
        cursor: str | None = start
        while cursor is not None and cursor not in state:
            state[cursor] = 1
            path.append(cursor)
            cursor = links.get(cursor)
        if cursor is not None and state[cursor] == 1:
            return "the page tree contains a cycle"
        total = depth.get(cursor, 0) if cursor is not None else 0
        for node in reversed(path):
            total += 0 if trashed[node] else 1
            depth[node] = total
            state[node] = 2
            if not trashed[node] and total > MAX_DEPTH:
                return f"the page tree is deeper than {MAX_DEPTH} levels"
    return None


def ancestor_rows(rows: Sequence[Mapping[str, Any]], page_id: str) -> list[Mapping[str, Any]]:
    by_id = {r["id"]: r for r in rows}
    chain: list[Mapping[str, Any]] = []
    seen = {page_id}
    cursor = by_id.get(page_id, {}).get("parent_page_id")
    while cursor is not None and cursor in by_id and cursor not in seen:
        seen.add(cursor)
        chain.append(by_id[cursor])
        cursor = by_id[cursor].get("parent_page_id")
    chain.reverse()
    return chain


def depths(rows: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    by_id = {r["id"]: r for r in rows}
    out: dict[str, int] = {}
    for row in rows:
        out[row["id"]] = len(ancestor_rows(rows, row["id"])) if row.get("parent_page_id") in by_id else 0
    return out


def window(
    rows: Sequence[Mapping[str, Any]], start: int, size: int
) -> tuple[list[Mapping[str, Any]], list[Mapping[str, Any]]]:
    chunk = list(rows[start : start + size])
    if not chunk:
        return [], []
    inside = {r["id"] for r in chunk}
    return [a for a in ancestor_rows(rows, chunk[0]["id"]) if a["id"] not in inside], chunk
