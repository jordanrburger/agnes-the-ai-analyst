from __future__ import annotations

import json
import math
import re
from decimal import Decimal, InvalidOperation
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

from src.knowledge_import.confluence_client import ConfluenceClient, ConfluenceError
from src.knowledge_import.convert import clean
from src.knowledge_import.source import PAGE_UNREADABLE_CODES, Incomplete, UserNames, paginate

FIELD_PAGE = 250
ENTRY_PAGE = 50
MAX_TEXT_CHARS = 32766
MAX_TITLE_CHARS = 200
PAGE_LINK_PREFIX = "/p/confluence/"
_URL = re.compile(r"(?i)https?://[^\s<>\"']+|(?<![\w/.:%-])//[^\s<>\"']+|(?<![\w/.:%-])/wiki/[^\s<>\"']+")
_TRAILING = ".,;:!?)]}'\""
ITEM_KEYS = {
    "select": {"id", "label"},
    "user": {"accountId"},
    "hyperlink": {"url", "label"},
    "jiraIssue": {"key", "cloudId", "serverId"},
    "pageLink": {"contentId"},
    "entryLink": {"entryId", "databaseContentId"},
    "attachment": {"mediaId"},
}
VALUE_KEYS = {"text": {"type", "plain", "rich"}, "aiSummary": {"type", "plain", "rich", "metadata"}}
LOSSY = {
    "attachment": "a file, which is not copied",
    "entryLink": "a link to another database entry, which a Sheet cannot keep",
}


class DatabaseUnreadable(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Cell:
    text: str
    number: bool = False


@dataclass
class Table:
    rows: list[list[Cell]] = field(default_factory=list)
    hrefs: list[str] = field(default_factory=list)
    lossy: list[tuple[int, int, str]] = field(default_factory=list)


@dataclass(frozen=True)
class Context:
    users: UserNames
    titles: Mapping[str, str]
    cloud_id: str
    origin: str
    rewrite: Callable[[str], str | None]
    site_base: str = ""


def _raw(value: Any) -> str:
    return clean(value) if isinstance(value, str) else json.dumps(value, sort_keys=True, ensure_ascii=False)


def empty(value: Any) -> bool:
    if isinstance(value, dict):
        return all(empty(v) for v in value.values())
    if isinstance(value, list):
        return all(empty(v) for v in value)
    return value is None or value == ""


def blank(value: dict[str, Any]) -> bool:
    return all(empty(v) for k, v in value.items() if k != "type")


def _shown(item: Any, text: str) -> str:
    return text if text or empty(item) else _raw(item)


def _joined(parts: list[str]) -> str:
    return ", ".join(p for p in parts if p)


def exact_decimal(value: Any) -> Decimal | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        return Decimal(repr(value)) if math.isfinite(value) else None
    if isinstance(value, str):
        try:
            parsed = Decimal(value.strip())
        except InvalidOperation:
            return None
        return parsed if parsed.is_finite() else None
    return None


def stored_exactly(text: str) -> bool:
    wanted = exact_decimal(text)
    if wanted is None:
        return False
    try:
        held = float(text)
    except ValueError:
        return False
    return math.isfinite(held) and Decimal(repr(held)) == wanted


def _number(value: Any) -> Cell:
    if isinstance(value, bool):
        return Cell(_raw(value))
    text = repr(value) if isinstance(value, float) else str(value) if isinstance(value, int) else value
    if not isinstance(text, str):
        return Cell(_raw(value))
    return Cell(text, number=stored_exactly(text))


def page_target(cloud_id: str, content_id: str) -> str:
    return f"{PAGE_LINK_PREFIX}{quote(cloud_id, safe='')}/{quote(content_id, safe='')}"


def linked_text(text: str, ctx: Context, table: Table) -> str:
    def swap(found: re.Match[str]) -> str:
        whole = found.group(0)
        url = whole.rstrip(_TRAILING)
        if url.startswith("//"):
            absolute = "https:" + url
        elif url.startswith("/"):
            absolute = ctx.site_base.rstrip("/") + url
        else:
            absolute = url
        target = ctx.rewrite(absolute)
        if target is not None and target.startswith(PAGE_LINK_PREFIX) and ctx.origin:
            table.hrefs.append(target)
            return ctx.origin + target + whole[len(url) :]
        table.hrefs.append(absolute)
        return whole

    return _URL.sub(swap, text)


def _listed(kind: str, items: list[Any], ctx: Context, table: Table) -> str:
    parts = []
    for item in items:
        part = item if isinstance(item, dict) else {}
        if kind == "select":
            text = clean(part.get("label"))
        elif kind == "user":
            account = part.get("accountId")
            text = (ctx.users.name(account) or "Unknown user") if isinstance(account, str) and account else ""
        elif kind == "hyperlink":
            url, label = clean(part.get("url")), clean(part.get("label"))
            text = f"{label} ({url})" if label and url and label != url else (url or label)
        elif kind == "jiraIssue":
            text = clean(part.get("key"))
        elif kind == "pageLink":
            content_id = clean(part.get("contentId"))
            title = ctx.titles.get(content_id) or content_id
            target = page_target(ctx.cloud_id, content_id)
            if content_id and ctx.origin:
                table.hrefs.append(target)
                text = f"{title} ({ctx.origin}{target})"
            else:
                text = ""
        elif kind == "entryLink":
            text = f"Entry {clean(part.get('entryId'))}" if part.get("entryId") else ""
        elif kind == "attachment":
            text = f"File {clean(part.get('mediaId'))}" if part.get("mediaId") else ""
        else:
            text = ""
        parts.append(_with_extras(text, part, ITEM_KEYS.get(kind, set())) if text else _shown(item, text))
    return _joined(parts)


def _with_extras(text: str, value: dict[str, Any], known: set[str]) -> str:
    extras = {k: v for k, v in value.items() if k not in known and not empty(v)}
    if not extras or not text:
        return text
    return f"{text} {_raw(extras)}"


def _rich_links(plain: str, rich: Any) -> str:
    if empty(rich):
        return plain
    found = [url.rstrip(_TRAILING) for url in _URL.findall(_raw(rich))]
    missing = [url for url in dict.fromkeys(found) if url and url not in plain]
    return f"{plain} ({', '.join(missing)})" if missing else plain


def _text(value: dict[str, Any], ctx: Context, table: Table) -> str:
    kind = value.get("type")
    raw = value.get("value")
    if kind in ("text", "aiSummary"):
        plain = value.get("plain")
        return _rich_links(clean(plain), value.get("rich")) if isinstance(plain, str) and plain else ""
    if kind == "checkbox" and isinstance(raw, bool):
        return "Yes" if raw else "No"
    if kind == "date" and isinstance(raw, str):
        return clean(raw)
    if kind in ("select", "user", "hyperlink", "jiraIssue", "pageLink", "entryLink", "attachment") and isinstance(
        raw, list
    ):
        return _listed(str(kind), raw, ctx, table)
    return ""


def render_value(value: Any, ctx: Context, table: Table, r: int, c: int) -> Cell:
    if value is None:
        return Cell("")
    if not isinstance(value, dict):
        raise DatabaseUnreadable(f"bad_response: row {r}, column {c} is not a field value")
    kind = value.get("type")
    if kind in LOSSY and not empty(value.get("value")):
        table.lossy.append((r, c, LOSSY[str(kind)]))
    known = VALUE_KEYS.get(str(kind), {"type", "value"})
    if kind == "number" and not empty(value.get("value")):
        number = _number(value.get("value"))
        extra = _with_extras(number.text, value, known)
        return number if extra == number.text else Cell(linked_text(extra, ctx, table))
    text = _with_extras(_text(value, ctx, table), value, known)
    if not text and not blank(value):
        text = _raw(value)
    if kind == "pageLink" and not ctx.origin and not empty(value.get("value")):
        table.lossy.append((r, c, "a link to a page that has no Agnes address"))
    return Cell(linked_text(text, ctx, table))


def read_table(
    client: ConfluenceClient,
    database_id: str,
    ctx: Context,
    *,
    max_cells: int,
    max_bytes: int,
) -> Table:
    safe = quote(database_id, safe="")
    table = Table()
    used = 0

    def charge(cell: Cell) -> Cell:
        nonlocal used
        if len(cell.text) > MAX_TEXT_CHARS:
            raise DatabaseUnreadable(f"too_large: a Sheet cell holds at most {MAX_TEXT_CHARS} characters")
        used += len(cell.text.encode("utf-8"))
        if used > max_bytes:
            raise DatabaseUnreadable(f"too_large: the database holds more than {max_bytes} bytes of text")
        return cell

    def admit(row: list[Cell]) -> None:
        if (len(table.rows) + 1) * len(row) > max_cells:
            raise DatabaseUnreadable(f"too_large: a Sheet holds at most {max_cells} cells")
        table.rows.append(row)

    try:
        fields: list[tuple[str, Cell]] = []
        for found in paginate(client, f"/api/v2/databases/{safe}/fields", limit=FIELD_PAGE):
            name = linked_text(clean(found.get("name")) or "Untitled", ctx, table)
            fields.append((str(found.get("id") or ""), charge(Cell(name))))
            if len(fields) > max_cells:
                raise DatabaseUnreadable(f"too_large: a Sheet holds at most {max_cells} cells")
        admit([cell for _, cell in fields])
        for entry in paginate(client, f"/api/v2/databases/{safe}/entries", limit=ENTRY_PAGE):
            values = entry.get("values")
            r = len(table.rows) + 1
            if not isinstance(values, dict):
                raise DatabaseUnreadable(f"bad_response: row {r} has no field values")
            admit(
                [
                    charge(render_value(values.get(field_id), ctx, table, r, c))
                    for c, (field_id, _) in enumerate(fields, 1)
                ]
            )
    except Incomplete:
        raise DatabaseUnreadable("listing_incomplete") from None
    except ConfluenceError as exc:
        if exc.code not in PAGE_UNREADABLE_CODES:
            raise
        raise DatabaseUnreadable(exc.code) from None
    return table


def cell_inputs(grid: list[list[Cell]]) -> list[dict[str, Any]]:
    from src.artifacts.sheets.validation import cell_name

    out = []
    for r, row in enumerate(grid, start=1):
        for c, cell in enumerate(row, start=1):
            if cell.text:
                out.append(
                    {"sheet": 0, "cell": cell_name(r, c), "input": cell.text if cell.number else "'" + cell.text}
                )
    return out


def build_workbook(grid: list[list[Cell]], limits: dict) -> bytes:
    from src.artifacts.sheets import engine
    from src.artifacts.sheets.validation import MAX_CELLS_PER_CALL

    snapshot = engine.new_workbook(limits)
    native, xlsx = snapshot.native, snapshot.xlsx
    budget = int(limits["max_sheet_diff_bytes"])
    batches: list[list[Any]] = [[]]
    used = 0
    for cell in cell_inputs(grid):
        size = len(cell["input"].encode("utf-8"))
        if batches[-1] and (len(batches[-1]) >= MAX_CELLS_PER_CALL or used + size > budget):
            batches.append([])
            used = 0
        batches[-1].append(cell)
        used += size
    for batch in batches:
        if batch:
            applied = engine.apply_cells(native, batch, limits)
            native, xlsx = applied.native, applied.xlsx
    return xlsx


def reader_version(svc: Any, artifact_id: str) -> tuple[int | None, str | None]:
    artifact = svc.repo.get(artifact_id)
    if artifact is None:
        return None, "The Sheet no longer exists."
    if artifact.get("status") == "trashed":
        return None, "The Sheet is in the trash."
    number = artifact.get("head_version")
    if number is None:
        return None, "The Sheet has no version readers can see."
    return int(number), None


def sheet_difference(svc: Any, artifact_id: str, number: int, grid: list[list[Cell]], limits: dict) -> str | None:
    from src.artifacts.sheets import engine
    from src.artifacts.sheets.validation import MAX_RANGE_CELLS, cell_name

    snapshot = engine.rebuild_native(svc.read_workbook(artifact_id, number), limits)
    tabs = list(snapshot.tabs)
    if len(tabs) != 1:
        return f"The Sheet has {len(tabs)} tabs; the import wrote one."
    width = max((len(row) for row in grid), default=0)
    if int(tabs[0]["rows"]) > len(grid) or int(tabs[0]["cols"]) > width:
        return "The Sheet has cells outside the table read from Confluence."
    if width == 0 or not grid:
        return None
    step = max(1, MAX_RANGE_CELLS // width)
    differing: list[tuple[int, int]] = []
    for top in range(1, len(grid) + 1, step):
        bottom = min(len(grid), top + step - 1)
        found = engine.read_range(snapshot.native, 0, f"{cell_name(top, 1)}:{cell_name(bottom, width)}", limits)
        for offset, line in enumerate(found.rows):
            r = top + offset
            for c, stored in enumerate(line, start=1):
                expected = grid[r - 1][c - 1] if c <= len(grid[r - 1]) else Cell("")
                if not _same(expected, stored.get("value")):
                    differing.append((r, c))
    if not differing:
        return None
    r, c = differing[0]
    if len(differing) == 1:
        return f"Row {r}, column {c} of the Sheet differs from Confluence."
    return f"{len(differing)} cells of the Sheet differ from Confluence; the first is row {r}, column {c}."


def _same(expected: Cell, value: Any) -> bool:
    if not expected.text:
        return value is None or value == ""
    if expected.number:
        stored = exact_decimal(value) if isinstance(value, (int, float)) else None
        return stored is not None and stored == exact_decimal(expected.text)
    return isinstance(value, str) and value == expected.text
