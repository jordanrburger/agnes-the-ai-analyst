from __future__ import annotations

import html
import math
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from src.artifacts.sheets.errors import LIMIT, SheetInputError
from src.artifacts.sheets.validation import column_name

_HEX_COLOUR = re.compile(r"^#[0-9A-Fa-f]{6}$")
_ALIGNMENTS = frozenset({"left", "center", "right", "justify"})
_URL_FORBIDDEN = re.compile(r"[\x00-\x20\x7f-\x9f\\]")
_MIN_WIDTH = 24
_MAX_WIDTH = 800
_HEADER_WIDTH = 48
_MIN_CELL_BYTES = 9
_MIN_ROW_BYTES = 24

_CSS = (
    "*{box-sizing:border-box}"
    "body{margin:0;font:14px/1.4 system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;color:#1f2328;background:#fff}"
    ".sheet-head{padding:16px 20px 8px}"
    ".sheet-head h1{font-size:20px;margin:0 0 4px}"
    ".sheet-count{margin:0;color:#59636e;font-size:13px}"
    ".tabs>input{position:absolute;opacity:0;width:1px;height:1px;pointer-events:none}"
    ".tab-bar{display:flex;flex-wrap:wrap;gap:4px;padding:0 20px;border-bottom:1px solid #d1d9e0}"
    ".tab-bar label{padding:6px 12px;cursor:pointer;border:1px solid transparent;border-bottom:none;"
    "border-radius:6px 6px 0 0;color:#59636e;white-space:pre}"
    ".panel{display:none;overflow:auto;padding:12px 20px 24px}"
    "table{border-collapse:collapse;table-layout:fixed}"
    "th,td{border:1px solid #d1d9e0;padding:2px 6px;height:22px;overflow:hidden;white-space:pre-wrap;"
    "overflow-wrap:anywhere;vertical-align:bottom}"
    "th{background:#f6f8fa;color:#59636e;font-weight:400;text-align:center}"
    "td.n{text-align:right}"
    "td a{color:#0969da}"
)


def _safe_colour(value: Any, resolve_color: Callable[[Any], Any] | None) -> str | None:
    if isinstance(value, list) and resolve_color is not None:
        try:
            value = resolve_color(value)
        except Exception:
            return None
    if isinstance(value, str) and _HEX_COLOUR.match(value):
        return value.lower()
    return None


def cell_style(style: Any, resolve_color: Callable[[Any], Any] | None = None) -> str:
    if not isinstance(style, dict):
        return ""
    rules: list[str] = []
    font = style.get("font")
    if isinstance(font, dict):
        if font.get("b") is True:
            rules.append("font-weight:700")
        if font.get("i") is True:
            rules.append("font-style:italic")
        if font.get("u") is True or (isinstance(font.get("u"), str) and font.get("u") in ("single", "double")):
            rules.append("text-decoration:underline")
        colour = _safe_colour(font.get("color"), resolve_color)
        if colour:
            rules.append(f"color:{colour}")
    fill = style.get("fill")
    if isinstance(fill, dict):
        colour = _safe_colour(fill.get("color"), resolve_color)
        if colour:
            rules.append(f"background:{colour}")
    alignment = style.get("alignment")
    if isinstance(alignment, dict):
        horizontal = alignment.get("horizontal")
        if isinstance(horizontal, str) and horizontal in _ALIGNMENTS:
            rules.append(f"text-align:{horizontal}")
    return ";".join(rules)


def safe_link(target: Any) -> str | None:
    if not isinstance(target, str) or not target or len(target) > 2048 or _URL_FORBIDDEN.search(target):
        return None
    try:
        parts = urlsplit(target)
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return None
    return target


def column_width(raw: Any) -> int:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw):
        return 90
    return int(min(_MAX_WIDTH, max(_MIN_WIDTH, round(raw))))


def _too_large(max_bytes: int) -> SheetInputError:
    return SheetInputError(LIMIT, f"The published page would be larger than {max_bytes} bytes.", limit="max_html_bytes")


def _sheet_cells(model: Any, sheet_count: int) -> list[dict[int, dict[int, None]]]:
    per_sheet: list[dict[int, dict[int, None]]] = [{} for _ in range(sheet_count)]
    for sheet, row, column in model.get_all_cells():
        if 0 <= sheet < sheet_count:
            per_sheet[sheet].setdefault(row, {})[column] = None
    return per_sheet


def _links(model: Any, sheet: int) -> dict[tuple[int, int], str]:
    out: dict[tuple[int, int], str] = {}
    for link in model.get_links(sheet) or []:
        if not isinstance(link, dict) or link.get("type") != "External":
            continue
        target = safe_link(link.get("target"))
        row, column = link.get("row"), link.get("column")
        if target and isinstance(row, int) and isinstance(column, int):
            out[(row, column)] = target
    return out


def _cell_html(model: Any, sheet: int, row: int, column: int, link: str | None, resolve_color: Any) -> str:
    text = html.escape(str(model.get_formatted_cell_value(sheet, row, column)), quote=True)
    value = model.get_cell_value(sheet, row, column)
    numeric = isinstance(value, (int, float)) and not isinstance(value, bool)
    style = cell_style(model.get_cell_style(sheet, row, column), resolve_color)
    attrs = ' class="n"' if numeric else ""
    if style:
        attrs += f' style="{html.escape(style, quote=True)}"'
    if link and text:
        text = f'<a href="{html.escape(link, quote=True)}" rel="noopener noreferrer">{text}</a>'
    return f"<td{attrs}>{text}</td>"


def render_html(model: Any, title: str, max_bytes: int, resolve_color: Callable[[Any], Any] | None = None) -> str:
    sheets = list(model.get_worksheets_properties())
    cells = _sheet_cells(model, len(sheets))
    extents = []
    estimate = 0
    for occupied in cells:
        max_row = max(occupied, default=0)
        max_column = max((max(columns) for columns in occupied.values()), default=0)
        extents.append((max_row, max_column))
        estimate += max_row * max_column * _MIN_CELL_BYTES + max_row * _MIN_ROW_BYTES
    if estimate > max_bytes:
        raise _too_large(max_bytes)
    safe_title = html.escape(str(title or ""), quote=True)
    count = len(sheets)
    head = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{safe_title}</title><style>{_CSS}"
    )
    tab_rules = "".join(
        f"#t{i}:checked~.panels>#p{i}{{display:block}}"
        f"#t{i}:checked~.tab-bar label[for=t{i}]{{color:#1f2328;border-color:#d1d9e0;background:#fff;font-weight:600}}"
        f"#t{i}:focus-visible~.tab-bar label[for=t{i}]{{outline:2px solid #0969da}}"
        for i in range(count)
    )
    pieces = [
        head,
        tab_rules,
        "</style></head><body>",
        f'<header class="sheet-head"><h1>{safe_title}</h1>',
        f'<p class="sheet-count">{count} sheet{"" if count == 1 else "s"}</p></header>',
        '<main class="tabs">',
    ]
    for i in range(count):
        pieces.append(f'<input type="radio" name="sheet-tab" id="t{i}"{" checked" if i == 0 else ""}>')
    pieces.append('<nav class="tab-bar">')
    for i, sheet in enumerate(sheets):
        name = html.escape(str(sheet.get("name", "") if isinstance(sheet, dict) else ""), quote=True)
        pieces.append(f'<label for="t{i}">{name}</label>')
    pieces.append('</nav><div class="panels">')
    size = sum(len(piece) for piece in pieces)
    for i in range(count):
        max_row, max_column = extents[i]
        occupied = cells[i]
        links = _links(model, i)
        section = [f'<section class="panel" id="p{i}"><table><colgroup><col style="width:{_HEADER_WIDTH}px">']
        for column in range(1, max_column + 1):
            section.append(f'<col style="width:{column_width(model.get_column_width(i, column))}px">')
        section.append("</colgroup><thead><tr><th></th>")
        section.extend(f"<th>{column_name(column)}</th>" for column in range(1, max_column + 1))
        section.append("</tr></thead><tbody>")
        for row in range(1, max_row + 1):
            row_cells = occupied.get(row, {})
            parts = [f"<tr><th>{row}</th>"]
            for column in range(1, max_column + 1):
                if column in row_cells:
                    parts.append(_cell_html(model, i, row, column, links.get((row, column)), resolve_color))
                else:
                    parts.append("<td></td>")
            parts.append("</tr>")
            line = "".join(parts)
            size += len(line)
            if size > max_bytes:
                raise _too_large(max_bytes)
            section.append(line)
        section.append("</tbody></table></section>")
        pieces.extend(section)
    pieces.append("</div></main></body></html>")
    document = "".join(pieces)
    if len(document.encode("utf-8")) > max_bytes:
        raise _too_large(max_bytes)
    return document
