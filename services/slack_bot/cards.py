from __future__ import annotations

import re
from typing import Any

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
TABLE_MAX_ROWS = 100
TABLE_MAX_COLUMNS = 20
TEXT_TABLE_MAX_ROWS = 30
TEXT_TABLE_CELL_CHARS = 24
CHART_MAX_CATEGORIES = 25
CHART_BAR_WIDTH = 20
SPARK_MAX_POINTS = 60
BUTTON_LABEL_MAX_CHARS = 75
FALLBACK_TEXT_MAX_CHARS = 3000

_SPARK = "▁▂▃▄▅▆▇█"
_EIGHTHS = " ▏▎▍▌▋▊▉"
_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_AUTOLINK_RE = re.compile(r"<(https?://[^\s<>|]+)>")
_SAFE_URL_RE = re.compile(r"^(https?://|mailto:)[^\s<>|]+$", re.IGNORECASE)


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
        for s in chart.series:
            if multi:
                lines.append(_plain(s.name, 40))
            for label, v in list(zip(cats, s.values))[:CHART_MAX_CATEGORIES]:
                lines.append(f"{'  ' if multi else ''}{label.ljust(width)}  {_bar(v, top)} {_fmt_number(v)}")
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


def _native_table(table: Table) -> list[dict[str, Any]]:
    cols = min(len(table.headers), TABLE_MAX_COLUMNS)
    body = table.rows[: TABLE_MAX_ROWS - 1]

    def cell(value: str) -> dict[str, str]:
        return {"type": "raw_text", "text": value if value.strip() else " "}

    block: dict[str, Any] = {
        "type": "table",
        "rows": [[cell(h) for h in table.headers[:cols]]] + [[cell(c) for c in row[:cols]] for row in body],
    }
    align = list(table.align[:cols]) + ["left"] * (cols - len(table.align[:cols]))
    if any(a != "left" for a in align):
        block["column_settings"] = [{"align": a} for a in align]
    out = [block]
    hidden_rows = len(table.rows) - len(body)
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


def element_blocks(element: Element, *, table_used: bool) -> list[dict[str, Any]]:
    if isinstance(element, Heading):
        return [{"type": "header", "text": {"type": "plain_text", "text": _plain(element.text, HEADER_MAX_CHARS)}}]
    if isinstance(element, Text):
        return [_section(chunk) for chunk in _chunks(to_mrkdwn(element.markdown), SECTION_MAX_CHARS)]
    if isinstance(element, Fields):
        return _fields_blocks(element)
    if isinstance(element, Table):
        return _preformatted(table_text(element)) if table_used else _native_table(element)
    if isinstance(element, Chart):
        return _chart_blocks(element)
    if isinstance(element, Code):
        return _preformatted(element.text)
    if isinstance(element, Divider):
        return [{"type": "divider"}]
    return []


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


def card_blocks(
    card: ReplyCard,
    *,
    chat_id: str = "",
    owner: str = "",
    is_dm: bool = True,
    reserve: int = 0,
) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    table_used = False
    for element in card.elements:
        rendered = element_blocks(element, table_used=table_used)
        if isinstance(element, Table) and not table_used:
            table_used = True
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
