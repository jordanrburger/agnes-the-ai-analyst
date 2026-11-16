from __future__ import annotations

import base64
import json
import logging
import re
from dataclasses import dataclass
from typing import Any

from app.chat.chart_image import chart_alt_text, chart_png
from app.chat.reply_cards import Chart, Code, Divider, Element, Fields, Heading, Metric, Note, ReplyCard, Table, Text
from app.chat.reply_text import chart_text, plain_cell
from app.chat.table_columns import delta_columns, numeric_columns

logger = logging.getLogger(__name__)

CARD_CONTENT_TYPE = "application/vnd.microsoft.card.adaptive"
PROMPT_MARKER = "agnes_prompt"
CARD_SCHEMA = "http://adaptivecards.io/schemas/adaptive-card.json"
CARD_VERSION = "1.5"
ACTIVITY_MAX_BYTES = 26_000
ACTIVITY_MAX_UTF16_BYTES = 38_000
TEXT_BLOCK_MAX_CHARS = 3000
FACTS_PER_SET = 10
TABLE_MAX_ROWS = 30
TABLE_MAX_COLUMNS = 8
TABLE_CELL_MAX_CHARS = 200
PROMPTS_MAX = 5
CHART_IMAGES_MAX = 4
CHART_IMAGE_ZOOM = 1.0
CHART_IMAGE_COLORS = 32
CHART_IMAGE_MAX_BYTES = 18_000
CHART_ALT_MAX_CHARS = 300
CHART_TITLE_MAX_CHARS = 200
CHART_LABEL_MAX_CHARS = 80
METRIC_LABEL_MAX_CHARS = 200
METRIC_VALUE_MAX_CHARS = 60
CHART_COLORS = (
    "categoricalBlue",
    "categoricalTeal",
    "categoricalMarigold",
    "categoricalPurple",
    "categoricalLightBlue",
    "categoricalGreen",
    "categoricalLavender",
    "categoricalLime",
    "categoricalRed",
)
SUMMARY_MAX_CHARS = 200
TOO_LARGE_NOTE = "This part of the answer is too large for Teams. Open the answer in the web chat."

_DATA_URI = re.compile(r"data:image/png;base64,[A-Za-z0-9+/=]+")
_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_SAFE_URL_RE = re.compile(r"^(https?://|mailto:)[^\s<>]+$", re.IGNORECASE)
_LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_CODE_LANGUAGES = {
    "bash": "Bash",
    "sh": "Bash",
    "shell": "Bash",
    "c": "C",
    "cpp": "C++",
    "c++": "C++",
    "cs": "C#",
    "csharp": "C#",
    "css": "CSS",
    "go": "Go",
    "graphql": "GraphQL",
    "html": "HTML",
    "java": "Java",
    "javascript": "JavaScript",
    "js": "JavaScript",
    "json": "JSON",
    "perl": "Perl",
    "php": "PHP",
    "powershell": "PowerShell",
    "python": "Python",
    "py": "Python",
    "sql": "SQL",
    "typescript": "TypeScript",
    "ts": "TypeScript",
    "xml": "XML",
}


@dataclass(frozen=True)
class CardMessage:
    activity: dict[str, Any]
    rest: tuple[Element, ...]


def wants_card(card: ReplyCard) -> bool:
    return bool(card.prompts) or any(isinstance(e, (Table, Chart, Metric)) for e in card.elements)


def _inline(markdown: str) -> str:
    def link(m: re.Match[str]) -> str:
        label, url = m.group(1), m.group(2)
        return f"[{label}]({url})" if _SAFE_URL_RE.match(url) else label

    out = re.sub(r"`([^`\n]+)`", r"\1", markdown)
    out = re.sub(r"~~(?=\S)(.+?)(?<=\S)~~", r"\1", out)
    out = re.sub(r"__(?=\S)(.+?)(?<=\S)__", r"**\1**", out)
    out = re.sub(r"(?<![\w*])\*(?=[^\s*])(.+?)(?<=[^\s*])\*(?![\w*])", r"_\1_", out)
    return _LINK_RE.sub(link, out)


def teams_markdown(markdown: str) -> str:
    out = ""
    previous_item = False
    for raw in (markdown or "").splitlines():
        if not raw.strip():
            previous_item = False
            continue
        item = bool(_LIST_ITEM_RE.match(raw))
        line = _inline(re.sub(r"^(\s*)[*+]\s+", r"\1- ", raw) if item else raw.strip())
        if out:
            out += "\r" if item and previous_item else "\n\n"
        out += line
        previous_item = item
    return out


def _text_block(text: str, **extra: Any) -> dict[str, Any]:
    return {"type": "TextBlock", "text": text, "wrap": True, **extra}


def _spans(text: str, limit: int, *, soft: bool = False) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    links = [m.span() for m in _LINK_RE.finditer(text)] if soft else []
    start, size = 0, len(text)
    while start < size:
        end, skip = min(start + limit, size), 0
        if end < size:
            newline = text.rfind("\n", start + 1, end + 1)
            space = text.rfind(" ", start + limit // 2, end + 1) if soft else -1
            if newline > start:
                end, skip = newline, 1
            elif space > start:
                end, skip = space, 1
        for link_start, link_end in links:
            if link_start < end < link_end and link_start > start:
                end, skip = link_start, 0
            elif link_start < end < link_end and link_end - start <= 2 * limit:
                end, skip = link_end, 0
        if text[start:end].strip():
            spans.append((start, end))
        start = end + skip
    return spans


def _chunks(text: str, limit: int, *, soft: bool = False) -> list[str]:
    return [text[start:end] for start, end in _spans(text, limit, soft=soft)]


def _preformatted(body: str, language: str = "") -> list[dict[str, Any]]:
    return [
        {
            "type": "CodeBlock",
            "codeSnippet": chunk,
            "language": _CODE_LANGUAGES.get(language.lower(), "PlainText"),
            "fallback": _text_block(chunk, fontType="Monospace"),
        }
        for chunk in _chunks(body, TEXT_BLOCK_MAX_CHARS)
    ]


def _note(text: str) -> dict[str, Any]:
    return _text_block(text, isSubtle=True, size="Small")


def _metric(metric: Metric) -> dict[str, Any]:
    first, *more = metric.changes or ("",)
    caption = " · ".join(p for p in (metric.label, metric.period) if p)
    items = [
        _text_block(plain_cell(caption, METRIC_LABEL_MAX_CHARS), isSubtle=True, size="Small"),
        _text_block(
            plain_cell(metric.value, METRIC_VALUE_MAX_CHARS), size="ExtraLarge", weight="Bolder", spacing="None"
        ),
    ]
    if first:
        items.append(_text_block(plain_cell(first, METRIC_LABEL_MAX_CHARS), size="Small", spacing="Small"))
    if more:
        items.append(_note(plain_cell(" · ".join(more), METRIC_LABEL_MAX_CHARS)))
    return {"type": "Container", "style": "emphasis", "bleed": False, "items": items}


def _table(table: Table, max_rows: int) -> dict[str, Any]:
    cols = min(len(table.headers), TABLE_MAX_COLUMNS)
    numeric = numeric_columns(table, cols)
    deltas = delta_columns(table, cols, numeric)
    markdown_rows = table.markdown_rows or table.rows

    def cell(text: str, **extra: Any) -> dict[str, Any]:
        return {"type": "TableCell", "items": [_text_block(text or " ", **extra)]}

    def body_cell(i: int, plain: str, markdown: str) -> dict[str, Any]:
        if deltas[i] and plain[:1] in "+-−":
            return cell(plain, color="Good" if plain[:1] == "+" else "Attention")
        return cell(plain_cell(teams_markdown(markdown), TABLE_CELL_MAX_CHARS))

    header = {
        "type": "TableRow",
        "cells": [cell(plain_cell(h, TABLE_CELL_MAX_CHARS), weight="Bolder") for h in table.headers[:cols]],
    }
    rows = [
        {
            "type": "TableRow",
            "cells": [
                body_cell(i, plain[i] if i < len(plain) else "", markdown[i] if i < len(markdown) else "")
                for i in range(cols)
            ],
        }
        for plain, markdown in zip(table.rows[:max_rows], markdown_rows[:max_rows])
    ]
    return {
        "type": "Table",
        "firstRowAsHeaders": True,
        "showGridLines": True,
        "columns": [
            {"width": 1, **({"horizontalCellContentAlignment": "Right"} if numeric[i] is not None else {})}
            for i in range(cols)
        ],
        "rows": [header, *rows],
    }


def _table_items(table: Table, max_rows: int) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = [_table(table, max_rows)]
    hidden_rows = max(0, len(table.rows) - max_rows)
    hidden_cols = max(0, len(table.headers) - TABLE_MAX_COLUMNS)
    notes = []
    if hidden_rows:
        notes.append(f"{hidden_rows} more row{'s' if hidden_rows != 1 else ''}")
    if hidden_cols:
        notes.append(f"{hidden_cols} more column{'s' if hidden_cols != 1 else ''}")
    if notes:
        items.append(_note(f"+{' and '.join(notes)} in the web chat"))
    return items


def _chart_text_items(chart: Chart) -> list[dict[str, Any]]:
    head = [_text_block(f"**{chart.title}**")] if chart.title else []
    if chart.subtitle:
        head.append(_note(chart.subtitle))
    return [*head, *_preformatted(chart_text(chart))]


def _chart_color(index: int) -> str:
    return CHART_COLORS[index % len(CHART_COLORS)]


def _chart_points(chart: Chart, values: tuple[float, ...]) -> list[dict[str, Any]]:
    return [
        {"x": plain_cell(category, CHART_LABEL_MAX_CHARS), "y": value}
        for category, value in zip(chart.categories, values)
    ]


def _chart_series(chart: Chart) -> list[dict[str, Any]]:
    return [
        {"legend": plain_cell(s.name, CHART_LABEL_MAX_CHARS), "color": _chart_color(i), "values": points}
        for i, s in enumerate(chart.series)
        if (points := _chart_points(chart, s.values))
    ]


def _chart_data(chart: Chart) -> tuple[str, dict[str, Any]] | None:
    if chart.kind == "pie" and chart.series:
        slices = [
            {"legend": plain_cell(category, CHART_LABEL_MAX_CHARS), "value": value}
            for category, value in zip(chart.categories, chart.series[0].values)
            if value > 0
        ]
        colored = [{**piece, "color": _chart_color(i)} for i, piece in enumerate(slices)]
        return ("Chart.Pie", {"data": colored}) if colored else None
    if chart.kind == "bar" and len(chart.series) == 1:
        points = _chart_points(chart, chart.series[0].values)
        return ("Chart.VerticalBar", {"color": _chart_color(0), "data": points}) if points else None
    series = _chart_series(chart)
    if not series:
        return None
    if chart.kind == "bar":
        return "Chart.VerticalBar.Grouped", {"data": series}
    if chart.kind == "line":
        return "Chart.Line", {"data": series}
    return None


def native_chart(chart: Chart) -> dict[str, Any] | None:
    shape = _chart_data(chart)
    if shape is None:
        return None
    kind, data = shape
    title = {"title": plain_cell(chart.title, CHART_TITLE_MAX_CHARS)} if chart.title else {}
    fallback = {"type": "Container", "items": _chart_text_items(chart)}
    return {"type": kind, **title, **data, "fallback": fallback}


def _chart_items(chart: Chart, image: str | None) -> list[dict[str, Any]]:
    native = native_chart(chart)
    if native is not None:
        return [native, _note(chart.subtitle)] if chart.subtitle else [native]
    if image is not None:
        return [{"type": "Image", "url": image, "altText": chart_alt_text(chart, CHART_ALT_MAX_CHARS)}]
    return _chart_text_items(chart)


def chart_image_url(chart: Chart) -> str | None:
    try:
        png = chart_png(chart, zoom=CHART_IMAGE_ZOOM, colors=CHART_IMAGE_COLORS)
    except Exception:
        logger.warning("Teams chart image failed for %r", chart.title, exc_info=True)
        return None
    if png is None:
        return None
    url = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    return url if len(url) <= CHART_IMAGE_MAX_BYTES else None


def chart_images(card: ReplyCard) -> dict[int, str]:
    charts = [(i, e) for i, e in enumerate(card.elements) if isinstance(e, Chart) and _chart_data(e) is None]
    images: dict[int, str] = {}
    for index, chart in charts[:CHART_IMAGES_MAX]:
        url = chart_image_url(chart)
        if url is not None:
            images[index] = url
    return images


def _split(element: Element) -> list[tuple[Element, int]]:
    if isinstance(element, Text):
        return [
            (Text(markdown=element.markdown[start:end]), start)
            for start, end in _spans(element.markdown, TEXT_BLOCK_MAX_CHARS, soft=True)
        ]
    if isinstance(element, Code):
        return [
            (Code(text=element.text[start:end], language=element.language), start)
            for start, end in _spans(element.text, TEXT_BLOCK_MAX_CHARS)
        ]
    if isinstance(element, Fields):
        return [
            (Fields(items=element.items[start : start + FACTS_PER_SET]), start)
            for start in range(0, len(element.items), FACTS_PER_SET)
        ]
    return [(element, 0)]


def _remaining(elements: tuple[Element, ...], index: int, start: int) -> tuple[Element, ...]:
    if index >= len(elements):
        return ()
    element = elements[index]
    if isinstance(element, Text):
        element = Text(markdown=element.markdown[start:])
    elif isinstance(element, Code):
        element = Code(text=element.text[start:], language=element.language)
    elif isinstance(element, Fields):
        element = Fields(items=element.items[start:])
    return (element, *elements[index + 1 :])


def _piece(element: Element, image: str | None) -> list[dict[str, Any]]:
    if isinstance(element, Heading):
        return [_text_block(plain_cell(element.text, 300), weight="Bolder", size="Medium")]
    if isinstance(element, Text):
        return [_text_block(teams_markdown(element.markdown))]
    if isinstance(element, Fields):
        facts = [{"title": plain_cell(label, 100), "value": teams_markdown(value)} for label, value in element.items]
        return [{"type": "FactSet", "facts": facts}]
    if isinstance(element, Table):
        if not element.rows:
            return _preformatted("  ".join(element.headers))
        return _table_items(element, TABLE_MAX_ROWS)
    if isinstance(element, Chart):
        return _chart_items(element, image)
    if isinstance(element, Code):
        return _preformatted(element.text, element.language)
    if isinstance(element, Divider):
        return [_text_block(" ", separator=True, spacing="Medium")]
    if isinstance(element, Metric):
        return [_metric(element)]
    if isinstance(element, Note):
        return [_note(teams_markdown(element.text))]
    return []


def _fit_piece(element: Element, piece: list[dict[str, Any]], summary: str) -> list[dict[str, Any]]:
    if fits(_activity(piece, [], summary)):
        return piece
    if isinstance(element, Chart):
        piece = _chart_text_items(element)
    elif isinstance(element, Table):
        rows = min(len(element.rows), TABLE_MAX_ROWS)
        while rows > 1 and not fits(_activity(piece, [], summary)):
            rows = max(1, rows * 3 // 4)
            piece = _table_items(element, rows)
    return piece if fits(_activity(piece, [], summary)) else [_note(TOO_LARGE_NOTE)]


def prompt_actions(card: ReplyCard, web_link: str | None, chat_id: str = "") -> list[dict[str, Any]]:
    actions: list[dict[str, Any]] = [
        {
            "type": "Action.Submit",
            "title": prompt.label,
            "data": {
                PROMPT_MARKER: chat_id,
                "msteams": {"type": "messageBack", "text": prompt.label, "displayText": prompt.label},
            },
        }
        for prompt in card.prompts[:PROMPTS_MAX]
    ]
    if web_link:
        actions.append({"type": "Action.OpenUrl", "title": "Open in web chat", "url": web_link})
    return actions


def _activity(body: list[dict[str, Any]], actions: list[dict[str, Any]], summary: str) -> dict[str, Any]:
    content: dict[str, Any] = {
        "type": "AdaptiveCard",
        "$schema": CARD_SCHEMA,
        "version": CARD_VERSION,
        "msteams": {"width": "Full"},
        "body": body,
    }
    if actions:
        content["actions"] = actions
    return {
        "type": "message",
        "summary": summary,
        "attachments": [{"contentType": CARD_CONTENT_TYPE, "content": content}],
    }


def activity_sizes(activity: dict[str, Any]) -> tuple[int, int]:
    raw = json.dumps(activity)
    return len(raw.encode("utf-8")), len(_DATA_URI.sub("", raw).encode("utf-16-le"))


def fits(activity: dict[str, Any]) -> bool:
    total, text = activity_sizes(activity)
    return total <= ACTIVITY_MAX_BYTES and text <= ACTIVITY_MAX_UTF16_BYTES


def summary_text(markdown: str) -> str:
    plain = re.sub(r"[*_`#>|]", "", markdown or "")
    return plain_cell(plain, SUMMARY_MAX_CHARS)


def card_messages(
    card: ReplyCard,
    *,
    summary: str,
    web_link: str | None = None,
    images: dict[int, str] | None = None,
    chat_id: str = "",
) -> list[CardMessage]:
    actions = prompt_actions(card, web_link, chat_id)
    messages: list[CardMessage] = []
    body: list[dict[str, Any]] = []
    first = (0, 0)
    for index, source in enumerate(card.elements):
        image = (images or {}).get(index)
        for element, start in _split(source):
            piece = _fit_piece(element, _piece(element, image), summary)
            if body and not fits(_activity(body + piece, [], summary)):
                messages.append(CardMessage(_activity(body, [], summary), _remaining(card.elements, *first)))
                body = []
            if not body:
                first = (index, start)
            body = body + piece
    if body and actions and not fits(_activity(body, actions, summary)):
        messages.append(CardMessage(_activity(body, [], summary), _remaining(card.elements, *first)))
        body, first = [], (len(card.elements), 0)
    if body or actions:
        messages.append(CardMessage(_activity(body, actions, summary), _remaining(card.elements, *first)))
    return messages
