from __future__ import annotations

import re
from typing import Any

from app.chat.chart_image import chart_alt_text
from app.chat.reply_cards import (
    Chart,
    Code,
    Divider,
    Element,
    Fields,
    Heading,
    ReplyCard,
    Table,
    Text,
)
from services.slack_bot.blocks import ACTION_PROMPT, PROMPTS_BLOCK_ID, encode_value

MAX_BLOCKS = 50
SECTION_MAX_CHARS = 3000
HEADER_MAX_CHARS = 150
FIELD_MAX_CHARS = 2000
FIELDS_PER_SECTION = 10
TABLE_MAX_COLUMNS = 20
TEXT_TABLE_MAX_ROWS = 30
TEXT_TABLE_CELL_CHARS = 24
CHART_MAX_CATEGORIES = 25
CHART_BAR_WIDTH = 20
SPARK_MAX_POINTS = 60
BUTTON_LABEL_MAX_CHARS = 75
FALLBACK_TEXT_MAX_CHARS = 3000
IMAGE_TITLE_MAX_CHARS = 2000
IMAGE_ALT_MAX_CHARS = 2000
VIZ_PER_MESSAGE = 2
VIZ_TITLE_MAX_CHARS = 50
VIZ_LABEL_MAX_CHARS = 20
VIZ_MAX_SEGMENTS = 12
VIZ_MAX_SERIES = 12
VIZ_MAX_POINTS = 20
DATA_TABLE_PAGE_SIZE = 10
DATA_TABLE_MAX_ROWS = 200
DATA_TABLE_MAX_CHARS = 12000
DATA_TABLE_MESSAGE_CHARS = 18000
DATA_TABLE_MIN_CHARS = 400
CAPTION_MAX_CHARS = 80
TAG_MAX_CHARS = 16
TAG_MAX_DISTINCT = 8
TAG_COLOR = "indigo"

_SPARK = "▁▂▃▄▅▆▇█"
_EIGHTHS = " ▏▎▍▌▋▊▉"
_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_AUTOLINK_RE = re.compile(r"<(https?://[^\s<>|]+)>")
_SAFE_URL_RE = re.compile(r"^(https?://|mailto:)[^\s<>|]+$", re.IGNORECASE)
_NUMBER_RE = re.compile(
    r"^(?P<sign>[+\-\u2212]?)\s*(?:[$\u20ac\u00a3\u00a5])?\s*(?P<num>\d[\d\s\u00a0\u202f,.]*?)\s*"
    r"(?P<unit>[KMBkmb]|%|pp|p\.b\.|K\u010d|CZK|USD|EUR)?$"
)
_DELTA_HEADER_RE = re.compile(
    r"(?i)(\bchange\b|\bchg\b|\bdelta\b|\bdiff|\u0394|\bgrowth\b|\b[qmwy]o[qmwy]\b|\bvs\.?\b|zm\u011bna|rozd\u00edl|r\u016fst)"
)
_SIGNED_PCT_RE = re.compile(r"^(?P<sign>[+\-\u2212])\s?\d[\d\s,.]*\s?(%|pp|p\.b\.)$")
_EMPTY_CELLS = frozenset({"", "-", "\u2013", "\u2014", "n/a", "N/A"})
_CELL_TOKEN_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)|\*\*(.+?)\*\*|`([^`]+)`|:([a-z0-9_+\-]+):")


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _inline_mrkdwn(segment: str) -> str:
    links: list[str] = []

    def keep(rendered: str) -> str:
        links.append(rendered)
        return f"\x00{len(links) - 1}\x00"

    def link(m: re.Match[str]) -> str:
        label, url = m.group(1), m.group(2)
        if not _SAFE_URL_RE.match(url):
            return keep(_escape(label))
        return keep(f"<{url}|{_escape(label).replace('|', '/')}>")

    out = _LINK_RE.sub(link, segment)
    out = _AUTOLINK_RE.sub(lambda m: keep(f"<{m.group(1)}>"), out)
    out = _escape(out)
    out = re.sub(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1", lambda m: f"\x01{m.group(2)}\x01", out)
    out = re.sub(r"(?<![\w*])\*(?=\S)(.+?)(?<=\S)\*(?![\w*])", r"_\1_", out)
    out = re.sub(r"~~(?=\S)(.+?)(?<=\S)~~", r"~\1~", out)
    out = out.replace("\x01", "*")
    return re.sub(r"\x00(\d+)\x00", lambda m: links[int(m.group(1))], out)


def to_mrkdwn(markdown: str) -> str:
    lines: list[str] = []
    for line in (markdown or "").splitlines():
        quote = ""
        m = re.match(r"^(\s*)>\s?(.*)$", line)
        if m:
            quote, line = "> ", m.group(1) + m.group(2)
        bullet = re.match(r"^(\s*)[-*+]\s+(.*)$", line)
        if bullet:
            line = f"{bullet.group(1)}• {bullet.group(2)}"
        parts = re.split(r"(`[^`\n]+`)", line)
        rendered = "".join(
            _escape(p) if p.startswith("`") and p.endswith("`") and len(p) > 1 else _inline_mrkdwn(p) for p in parts
        )
        lines.append(quote + rendered)
    return "\n".join(lines).strip("\n")


def _plain(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _chunks(text: str, limit: int) -> list[str]:
    out: list[str] = []
    rest = text
    while len(rest) > limit:
        cut = rest.rfind("\n\n", 0, limit)
        if cut <= 0:
            cut = rest.rfind("\n", 0, limit)
        if cut <= 0:
            cut = limit
        out.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip("\n")
    if rest.strip():
        out.append(rest)
    return out


def _section(text: str) -> dict[str, Any]:
    return {"type": "section", "text": {"type": "mrkdwn", "text": text}}


def _context(text: str) -> dict[str, Any]:
    return {"type": "context", "elements": [{"type": "mrkdwn", "text": text}]}


def _preformatted(body: str, *, title: str = "") -> list[dict[str, Any]]:
    head = f"*{_escape(title)}*\n" if title else ""
    safe = _escape(body.replace("```", "'''"))
    room = SECTION_MAX_CHARS - len(head) - 8
    return [_section(f"{head if i == 0 else ''}```{chunk}```") for i, chunk in enumerate(_chunks(safe, room))]


def _fmt_number(value: float) -> str:
    if float(value).is_integer():
        return f"{value:,.0f}"
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def _bar(value: float, top: float, width: int = CHART_BAR_WIDTH) -> str:
    if top <= 0 or value <= 0:
        return ""
    eighths = round(value / top * width * 8)
    full, part = divmod(eighths, 8)
    return "█" * full + (_EIGHTHS[part] if part else "")


def _spark(values: tuple[float, ...]) -> str:
    vals = list(values)
    if len(vals) > SPARK_MAX_POINTS:
        step = len(vals) / SPARK_MAX_POINTS
        vals = [vals[int(i * step)] for i in range(SPARK_MAX_POINTS)]
    lo, hi = min(vals), max(vals)
    span = hi - lo
    return "".join(_SPARK[0 if span == 0 else round((v - lo) / span * (len(_SPARK) - 1))] for v in vals)


def _label_width(labels: list[str]) -> int:
    return min(max((len(lb) for lb in labels), default=0), TEXT_TABLE_CELL_CHARS)


def chart_text(chart: Chart) -> str:
    cats = [_plain(c, TEXT_TABLE_CELL_CHARS) for c in chart.categories]
    more = max(0, len(cats) - CHART_MAX_CATEGORIES)
    lines: list[str] = []
    if chart.kind == "pie":
        values = chart.series[0].values
        total = sum(values) or 1.0
        width = _label_width(cats)
        for label, v in list(zip(cats, values))[:CHART_MAX_CATEGORIES]:
            lines.append(f"{label.ljust(width)}  {_bar(v, total).ljust(CHART_BAR_WIDTH)}  {v / total:6.1%}")
    elif chart.kind == "bar":
        width = _label_width(cats)
        multi = len(chart.series) > 1
        top = max((max(s.values, default=0.0) for s in chart.series), default=0.0)
        shown = [list(zip(cats, s.values))[:CHART_MAX_CATEGORIES] for s in chart.series]
        num_width = max((len(_fmt_number(v)) for pairs in shown for _, v in pairs), default=0)
        for s, pairs in zip(chart.series, shown):
            if multi:
                lines.append(_plain(s.name, 40))
            for label, v in pairs:
                bar = _bar(v, top).ljust(CHART_BAR_WIDTH)
                lines.append(f"{'  ' if multi else ''}{label.ljust(width)}  {bar}  {_fmt_number(v).rjust(num_width)}")
    else:
        names = [_plain(s.name, TEXT_TABLE_CELL_CHARS) for s in chart.series]
        width = _label_width(names)
        for name, s in zip(names, chart.series):
            lines.append(
                f"{name.ljust(width)}  {_spark(s.values)}  {_fmt_number(min(s.values))} – {_fmt_number(max(s.values))}"
            )
        if cats:
            lines.append(f"{''.ljust(width)}  {cats[0]} → {cats[-1]}")
        more = 0
    if more:
        lines.append(f"… +{more} more")
    return "\n".join(lines)


def _chart_blocks(chart: Chart) -> list[dict[str, Any]]:
    return _preformatted(chart_text(chart), title=chart.title)


def _viz_labels(labels: list[str]) -> list[str]:
    out: list[str] = []
    for label in labels:
        base = _plain(label, VIZ_LABEL_MAX_CHARS) or "-"
        candidate, n = base, 2
        while candidate in out:
            suffix = f" {n}"
            candidate = base[: VIZ_LABEL_MAX_CHARS - len(suffix)] + suffix
            n += 1
        out.append(candidate)
    return out


def _downsample(n: int, limit: int) -> list[int]:
    if n <= limit:
        return list(range(n))
    return sorted({round(i * (n - 1) / (limit - 1)) for i in range(limit)})


def viz_block(chart: Chart) -> dict[str, Any] | None:
    title = _plain(chart.title, VIZ_TITLE_MAX_CHARS) or "Chart"
    if chart.kind == "pie":
        pairs = [(c, v) for c, v in zip(chart.categories, chart.series[0].values) if v > 0] if chart.series else []
        if not pairs:
            return None
        if len(pairs) > VIZ_MAX_SEGMENTS:
            pairs.sort(key=lambda p: p[1], reverse=True)
            rest = sum(v for _, v in pairs[VIZ_MAX_SEGMENTS - 1 :])
            pairs = pairs[: VIZ_MAX_SEGMENTS - 1] + [("Other", rest)]
        labels = _viz_labels([c for c, _ in pairs])
        return {
            "type": "data_visualization",
            "title": title,
            "chart": {"type": "pie", "segments": [{"label": lb, "value": v} for lb, (_, v) in zip(labels, pairs)]},
        }
    if not chart.series or len(chart.series) > VIZ_MAX_SERIES or not chart.categories:
        return None
    if chart.kind == "bar" and len(chart.categories) > VIZ_MAX_POINTS:
        return None
    keep = _downsample(len(chart.categories), VIZ_MAX_POINTS)
    categories = _viz_labels([chart.categories[i] for i in keep])
    names = _viz_labels([s.name for s in chart.series])
    return {
        "type": "data_visualization",
        "title": title,
        "chart": {
            "type": chart.kind,
            "series": [
                {"name": name, "data": [{"label": categories[j], "value": s.values[i]} for j, i in enumerate(keep)]}
                for name, s in zip(names, chart.series)
            ],
            "axis_config": {"categories": categories},
        },
    }


def _number_parts(text: str) -> tuple[re.Match[str], str] | None:
    m = _NUMBER_RE.match((text or "").strip())
    if not m:
        return None
    return m, re.sub(r"[\s\u00a0\u202f]", "", m.group("num"))


def _decimal_hint(digits: str) -> str | None:
    if "," in digits and "." in digits:
        return "," if digits.rfind(",") > digits.rfind(".") else "."
    if re.fullmatch(r"\d{1,3}(\.\d{3}){2,}", digits):
        return ","
    if re.fullmatch(r"\d{1,3}(,\d{3}){2,}", digits):
        return "."
    if "," in digits and not re.fullmatch(r"\d{1,3}(,\d{3})+", digits):
        return ","
    if "." in digits and not re.fullmatch(r"\d{1,3}(\.\d{3})+", digits):
        return "."
    return None


def parse_number(text: str, decimal: str | None = None) -> float | None:
    parts = _number_parts(text)
    if parts is None:
        return None
    m, digits = parts
    mark = decimal or _decimal_hint(digits) or "."
    group = "," if mark == "." else "."
    whole, _, fraction = digits.partition(mark)
    if mark in fraction or group in fraction:
        return None
    if group in whole and not re.fullmatch(rf"\d{{1,3}}(\{group}\d{{3}})+", whole):
        return None
    try:
        value = float(whole.replace(group, "") + ("." + fraction if fraction else ""))
    except ValueError:
        return None
    value *= {"k": 1e3, "m": 1e6, "b": 1e9}.get((m.group("unit") or "").lower(), 1)
    return -value if m.group("sign") in ("-", "\u2212") else value


def _column_values(table: Table, i: int) -> list[str]:
    return [r[i].strip() for r in table.rows if i < len(r) and r[i].strip() not in _EMPTY_CELLS]


def _numeric_columns(table: Table, cols: int) -> list[str | None]:
    out: list[str | None] = []
    for i in range(cols):
        values = _column_values(table, i)
        parts = [_number_parts(v) for v in values]
        hints = {_decimal_hint(p[1]) for p in parts if p is not None} - {None}
        mark = next(iter(hints)) if len(hints) == 1 else "." if not hints else None
        numeric = bool(values) and mark is not None and all(parse_number(v, mark) is not None for v in values)
        out.append(mark if numeric else None)
    return out


def _tag_columns(table: Table, cols: int, numeric: list[str | None]) -> list[bool]:
    out = []
    for i in range(cols):
        values = _column_values(table, i)
        distinct = set(values)
        out.append(
            i > 0
            and numeric[i] is None
            and len(values) >= 2
            and len(distinct) < len(values)
            and len(distinct) <= TAG_MAX_DISTINCT
            and all(len(v) <= TAG_MAX_CHARS for v in values)
        )
    return out


def _delta_columns(table: Table, cols: int, numeric: list[str | None]) -> list[bool]:
    out = []
    for i in range(cols):
        values = _column_values(table, i)
        header = table.headers[i] if i < len(table.headers) else ""
        signed = bool(values) and all(v[:1] in "+-\u2212" for v in values) and any(v.startswith("+") for v in values)
        out.append(numeric[i] is not None and (signed or bool(_DELTA_HEADER_RE.search(header))))
    return out


def _rich_cell(markdown: str, *, as_tag: bool = False, as_delta: bool = False) -> dict[str, Any] | None:
    text = markdown.strip()
    if not text:
        return None
    pct = _SIGNED_PCT_RE.match(text)
    sign = pct.group("sign") if pct else text[:1] if as_delta and text[:1] in "+-\u2212" else ""
    elements: list[dict[str, Any]] = []
    if sign:
        elements.append({"type": "tag", "text": text, "color": "green" if sign == "+" else "red"})
    elif as_tag and not _CELL_TOKEN_RE.search(text):
        elements.append({"type": "tag", "text": text, "color": TAG_COLOR})
    elif _CELL_TOKEN_RE.search(text):
        pos = 0
        for m in _CELL_TOKEN_RE.finditer(text):
            if m.start() > pos:
                elements.append({"type": "text", "text": text[pos : m.start()]})
            label, url, bold, code, emoji = m.group(1), m.group(2), m.group(3), m.group(4), m.group(5)
            if label is not None and _SAFE_URL_RE.match(url):
                elements.append({"type": "link", "url": url, "text": label, "style": {"bold": True}})
            elif label is not None:
                elements.append({"type": "text", "text": label})
            elif bold is not None:
                elements.append({"type": "text", "text": bold, "style": {"bold": True}})
            elif code is not None:
                elements.append({"type": "text", "text": code, "style": {"code": True}})
            else:
                elements.append({"type": "emoji", "name": emoji})
            pos = m.end()
        if pos < len(text):
            elements.append({"type": "text", "text": text[pos:]})
    else:
        return None
    return {"type": "rich_text", "elements": [{"type": "rich_text_section", "elements": elements}]}


def _raw_cell(text: str) -> dict[str, Any]:
    return {"type": "raw_text", "text": text if text.strip() else " "}


def _cell_chars(cell: dict[str, Any]) -> int:
    if cell["type"] == "rich_text":
        return sum(
            len(e.get("text", "")) + len(e.get("url", "")) + len(e.get("name", ""))
            for e in cell["elements"][0]["elements"]
        )
    return len(cell.get("text", ""))


def _native_table(table: Table, *, caption: str = "", budget: int = DATA_TABLE_MAX_CHARS) -> list[dict[str, Any]]:
    cols = min(len(table.headers), TABLE_MAX_COLUMNS)
    if not table.rows:
        return _preformatted(table_text(table))
    numeric = _numeric_columns(table, cols)
    tags = _tag_columns(table, cols, numeric)
    deltas = _delta_columns(table, cols, numeric)
    limit = min(DATA_TABLE_MAX_CHARS, budget)
    markdown_rows = table.markdown_rows or table.rows
    header = [_raw_cell(_plain(h, HEADER_MAX_CHARS)) for h in table.headers[:cols]]
    rows: list[list[dict[str, Any]]] = []
    used = sum(_cell_chars(c) for c in header)
    for plain_row, md_row in zip(table.rows[:DATA_TABLE_MAX_ROWS], markdown_rows[:DATA_TABLE_MAX_ROWS]):
        row = []
        for i in range(cols):
            plain = plain_row[i] if i < len(plain_row) else ""
            rich = _rich_cell(md_row[i] if i < len(md_row) else "", as_tag=tags[i], as_delta=deltas[i])
            mark = numeric[i]
            number = parse_number(plain, mark) if mark is not None else None
            if rich is not None:
                row.append(rich)
            elif number is not None:
                row.append({"type": "raw_number", "value": number, "text": plain})
            else:
                row.append(_raw_cell(plain))
        used += sum(_cell_chars(c) for c in row)
        if used > limit:
            break
        rows.append(row)
    if not rows:
        return _preformatted(table_text(table))
    block = {
        "type": "data_table",
        "caption": _plain(caption, HEADER_MAX_CHARS),
        "rows": [header] + rows,
        "page_size": min(len(rows), DATA_TABLE_PAGE_SIZE),
    }
    out: list[dict[str, Any]] = [block]
    hidden_rows = len(table.rows) - len(rows)
    hidden_cols = len(table.headers) - cols
    notes = []
    if hidden_rows:
        notes.append(f"{hidden_rows} more row{'s' if hidden_rows != 1 else ''}")
    if hidden_cols:
        notes.append(f"{hidden_cols} more column{'s' if hidden_cols != 1 else ''}")
    if notes:
        out.append(_context(f"+{' and '.join(notes)} in the web chat"))
    return out


def table_text(table: Table) -> str:
    rows = [table.headers] + list(table.rows[:TEXT_TABLE_MAX_ROWS])
    cols = len(table.headers)
    cells = [[_plain(r[i] if i < len(r) else "", TEXT_TABLE_CELL_CHARS) for i in range(cols)] for r in rows]
    widths = [max(len(row[i]) for row in cells) for i in range(cols)]
    lines = []
    for n, row in enumerate(cells):
        parts = [
            row[i].rjust(widths[i]) if i < len(table.align) and table.align[i] == "right" else row[i].ljust(widths[i])
            for i in range(cols)
        ]
        lines.append("  ".join(parts).rstrip())
        if n == 0:
            lines.append("  ".join("-" * w for w in widths))
    hidden = len(table.rows) - (len(rows) - 1)
    if hidden > 0:
        lines.append(f"… +{hidden} more rows")
    return "\n".join(lines)


def _fields_blocks(fields: Fields) -> list[dict[str, Any]]:
    out = []
    for start in range(0, len(fields.items), FIELDS_PER_SECTION):
        group = fields.items[start : start + FIELDS_PER_SECTION]
        out.append(
            {
                "type": "section",
                "fields": [
                    {
                        "type": "mrkdwn",
                        "text": f"*{_escape(_plain(label, 100))}*\n{to_mrkdwn(value)}"[:FIELD_MAX_CHARS],
                    }
                    for label, value in group
                ],
            }
        )
    return out


def element_blocks(
    element: Element,
    *,
    table_budget: int = DATA_TABLE_MESSAGE_CHARS,
    viz_used: int = 0,
    caption: str = "",
    image_file_id: str = "",
) -> list[dict[str, Any]]:
    if isinstance(element, Heading):
        return [{"type": "header", "text": {"type": "plain_text", "text": _plain(element.text, HEADER_MAX_CHARS)}}]
    if isinstance(element, Text):
        return [_section(chunk) for chunk in _chunks(to_mrkdwn(element.markdown), SECTION_MAX_CHARS)]
    if isinstance(element, Fields):
        return _fields_blocks(element)
    if isinstance(element, Table):
        if table_budget < DATA_TABLE_MIN_CHARS:
            return _preformatted(table_text(element))
        return _native_table(element, caption=caption, budget=table_budget)
    if isinstance(element, Chart) and image_file_id:
        return [image_block(element, image_file_id)]
    if isinstance(element, Chart):
        viz = viz_block(element) if viz_used < VIZ_PER_MESSAGE else None
        return [viz] if viz is not None else _chart_blocks(element)
    if isinstance(element, Code):
        return _preformatted(element.text)
    if isinstance(element, Divider):
        return [{"type": "divider"}]
    return []


def image_block(chart: Chart, file_id: str) -> dict[str, Any]:
    title = _plain(chart.title, IMAGE_TITLE_MAX_CHARS) or "Chart"
    return {
        "type": "image",
        "slack_file": {"id": file_id},
        "alt_text": chart_alt_text(chart, IMAGE_ALT_MAX_CHARS),
        "title": {"type": "plain_text", "text": title},
    }


def _caption_before(elements: tuple[Element, ...], index: int) -> str:
    if index == 0:
        return ""
    prev = elements[index - 1]
    if isinstance(prev, Heading):
        return prev.text
    if isinstance(prev, Text):
        last = prev.markdown.strip().splitlines()[-1].strip() if prev.markdown.strip() else ""
        if last.endswith(":"):
            lead = re.sub(r"\s*\(.*$", "", re.sub(r"[*_`]", "", last[:-1])).strip()
            return _plain(lead, CAPTION_MAX_CHARS)
    return ""


def prompt_actions_block(card: ReplyCard, *, chat_id: str, owner: str, is_dm: bool) -> dict[str, Any] | None:
    if not card.prompts or not chat_id or not owner:
        return None
    return {
        "type": "actions",
        "block_id": PROMPTS_BLOCK_ID,
        "elements": [
            {
                "type": "button",
                "action_id": f"{ACTION_PROMPT}:{i}",
                "text": {"type": "plain_text", "text": _plain(p.label, BUTTON_LABEL_MAX_CHARS)},
                "value": encode_value({"chat_id": chat_id, "owner": owner, "text": p.label, "dm": int(is_dm)}),
            }
            for i, p in enumerate(card.prompts[:5])
        ],
    }


def _element_chars(element: Element) -> int:
    if isinstance(element, Text):
        return len(element.markdown)
    if isinstance(element, Heading):
        return len(element.text)
    if isinstance(element, Fields):
        return sum(len(label) + len(value) for label, value in element.items)
    if isinstance(element, Code):
        return len(element.text)
    if isinstance(element, Chart):
        return len(element.title) + len(element.subtitle)
    return 0


def card_blocks(
    card: ReplyCard,
    *,
    chat_id: str = "",
    owner: str = "",
    is_dm: bool = True,
    reserve: int = 0,
    images: dict[int, str] | None = None,
) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    table_budget = DATA_TABLE_MESSAGE_CHARS - sum(_element_chars(e) for e in card.elements)
    viz_used = 0
    for index, element in enumerate(card.elements):
        rendered = element_blocks(
            element,
            table_budget=table_budget,
            viz_used=viz_used,
            caption=_caption_before(card.elements, index),
            image_file_id=(images or {}).get(index, ""),
        )
        table_budget -= sum(
            len(b["caption"]) + sum(_cell_chars(cell) for row in b["rows"] for cell in row)
            for b in rendered
            if b.get("type") == "data_table"
        )
        viz_used += sum(1 for b in rendered if b.get("type") == "data_visualization")
        blocks.extend(rendered)
    actions = prompt_actions_block(card, chat_id=chat_id, owner=owner, is_dm=is_dm)
    room = MAX_BLOCKS - reserve - (1 if actions else 0)
    if len(blocks) > room:
        blocks = blocks[: room - 1] + [_context("The rest of this answer is in the web chat.")]
    if actions:
        blocks.append(actions)
    return blocks


def plain_blocks(markdown: str) -> list[dict[str, Any]]:
    return [_section(chunk) for chunk in _chunks(to_mrkdwn(markdown), SECTION_MAX_CHARS)][: MAX_BLOCKS - 4]


def fallback_text(markdown: str) -> str:
    return _plain(markdown, FALLBACK_TEXT_MAX_CHARS) or " "
