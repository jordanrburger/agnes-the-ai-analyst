from __future__ import annotations

from app.instance_config import get_instance_brand_short
import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import quote

from app.chat.answer_views import has_view, views_to_markdown
from app.chat.sources import (
    extract_block,
    parse_claims,
    strip_block,
    strip_next_actions_block,
    strip_run_report_block,
)
from src.next_actions import extract_next_actions

ChartKind = Literal["bar", "line", "area", "pie"]
Align = Literal["left", "center", "right"]


@dataclass(frozen=True)
class Heading:
    text: str


@dataclass(frozen=True)
class Text:
    markdown: str


@dataclass(frozen=True)
class Fields:
    items: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Table:
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    align: tuple[Align, ...]
    markdown_rows: tuple[tuple[str, ...], ...] = ()


@dataclass(frozen=True)
class Series:
    name: str
    values: tuple[float, ...]


@dataclass(frozen=True)
class Chart:
    title: str
    kind: ChartKind
    categories: tuple[str, ...]
    series: tuple[Series, ...]
    subtitle: str = ""


@dataclass(frozen=True)
class Code:
    text: str
    language: str = ""


@dataclass(frozen=True)
class Divider:
    pass


@dataclass(frozen=True)
class Metric:
    label: str
    value: str
    period: str
    changes: tuple[str, ...] = ()


@dataclass(frozen=True)
class Note:
    text: str


@dataclass(frozen=True)
class PromptButton:
    label: str


Element = Heading | Text | Fields | Table | Chart | Code | Divider | Metric | Note


@dataclass(frozen=True)
class ReplyCard:
    elements: tuple[Element, ...]
    prompts: tuple[PromptButton, ...] = field(default_factory=tuple)

    @property
    def empty(self) -> bool:
        return not self.elements and not self.prompts


_FENCE_RE = re.compile(r"^\s*```\s*([A-Za-z0-9_+-]*)\s*$")
_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
_DIVIDER_RE = re.compile(r"^\s{0,3}([-*_])(\s*\1){2,}\s*$")
_TABLE_SEP_CELL_RE = re.compile(r"^\s*:?-{1,}:?\s*$")
_FIELD_ITEM_RE = re.compile(
    r"^\s*[-*+]\s+\*\*(?P<label>[^*]+?)\s*(?P<inner>:)?\*\*\s*(?P<sep>[:\u2013\u2014-])?\s*(?P<value>.+?)\s*$"
)

_FLINT_KIND: dict[str, ChartKind] = {
    "bar chart": "bar",
    "grouped bar chart": "bar",
    "stacked bar chart": "bar",
    "line chart": "line",
    "area chart": "area",
    "pie chart": "pie",
}

FIELDS_MIN_ITEMS = 2
FIELDS_MAX_VALUE_CHARS = 120


def visible_reply(content: str) -> str:
    return views_to_markdown(strip_run_report_block(strip_next_actions_block(strip_block(content or "")))).strip()


def streaming_safe(content: str) -> str:
    text = visible_reply(content)
    fences = [m.start() for m in re.finditer(r"^\s*```", text, re.MULTILINE)]
    if len(fences) % 2 == 1:
        text = text[: fences[-1]]
    return text.rstrip()


def answer_after_tools(content: str, final_segment: str) -> str:
    segment = (final_segment or "").strip()
    body = (content or "").rstrip()
    if not segment or len(segment) >= len(body):
        return content
    if body.endswith(segment):
        return body[len(body) - len(segment) :]
    return content


def build_reply_card(content: str, *, with_prompts: bool = True) -> ReplyCard:
    prompts = tuple(PromptButton(label=p) for p in extract_next_actions(content or "")) if with_prompts else ()
    elements = parse_elements(visible_reply(content))
    if has_view(content or ""):
        assumed = [c.ref for c in parse_claims(extract_block(content) or "") if c.kind == "assumption"]
        if assumed:
            elements.append(Note(text="Assumptions: " + "; ".join(assumed)))
    return ReplyCard(elements=tuple(elements), prompts=prompts)


def parse_elements(markdown: str) -> list[Element]:
    lines = (markdown or "").splitlines()
    out: list[Element] = []
    prose: list[str] = []

    def flush_prose() -> None:
        if not prose:
            return
        out.extend(_prose_elements(prose))
        prose.clear()

    i = 0
    while i < len(lines):
        line = lines[i]
        fence = _FENCE_RE.match(line)
        if fence:
            end = _closing_fence(lines, i + 1)
            if end is None:
                prose.extend(lines[i:])
                break
            flush_prose()
            out.append(_fenced_element(fence.group(1).lower(), "\n".join(lines[i + 1 : end])))
            i = end + 1
            continue
        heading = _HEADING_RE.match(line)
        if heading:
            flush_prose()
            out.append(Heading(text=_plain_inline(heading.group(2))))
            i += 1
            continue
        if _DIVIDER_RE.match(line) and not (prose and prose[-1].strip()):
            flush_prose()
            out.append(Divider())
            i += 1
            continue
        table_end = _table_end(lines, i)
        if table_end is not None:
            flush_prose()
            table = _parse_table(lines[i:table_end])
            if table is not None:
                out.append(table)
            i = table_end
            continue
        prose.append(line)
        i += 1
    flush_prose()
    return out


def _closing_fence(lines: list[str], start: int) -> int | None:
    for j in range(start, len(lines)):
        if lines[j].strip().startswith("```") and lines[j].strip().strip("`").strip() == "":
            return j
    return None


def _fenced_element(language: str, body: str) -> Element:
    if language == "flint":
        chart = flint_chart(body)
        if chart is not None:
            return chart
    return Code(text=body, language=language)


def _split_row(line: str) -> list[str]:
    cells = line.strip()
    cells = cells.removeprefix("|")
    if cells.endswith("|") and not cells.endswith("\\|"):
        cells = cells[:-1]
    parts = re.split(r"(?<!\\)\|", cells)
    return [p.replace("\\|", "|").strip() for p in parts]


def _table_end(lines: list[str], start: int) -> int | None:
    if start + 1 >= len(lines) or "|" not in lines[start]:
        return None
    sep = _split_row(lines[start + 1])
    if not sep or not all(_TABLE_SEP_CELL_RE.match(c) for c in sep):
        return None
    if len(sep) != len(_split_row(lines[start])):
        return None
    end = start + 2
    while end < len(lines) and "|" in lines[end] and lines[end].strip():
        end += 1
    return end


def _align_of(cell: str) -> Align:
    c = cell.strip()
    if c.startswith(":") and c.endswith(":"):
        return "center"
    if c.endswith(":"):
        return "right"
    return "left"


def _parse_table(block: list[str]) -> Table | None:
    headers = tuple(_plain_inline(h) for h in _split_row(block[0]))
    if not any(headers):
        return None
    width = len(headers)
    align = tuple(_align_of(c) for c in _split_row(block[1]))
    rows: list[tuple[str, ...]] = []
    markdown_rows: list[tuple[str, ...]] = []
    for raw in block[2:]:
        cells = (_split_row(raw) + [""] * width)[:width]
        markdown_rows.append(tuple(cells))
        rows.append(tuple(_plain_inline(c) for c in cells))
    return Table(headers=headers, rows=tuple(rows), align=align, markdown_rows=tuple(markdown_rows))


def _prose_elements(prose: list[str]) -> list[Element]:
    out: list[Element] = []
    paragraph: list[str] = []
    items: list[tuple[str, str]] = []
    item_lines: list[str] = []

    def flush_paragraph() -> None:
        text = "\n".join(paragraph).strip("\n")
        if text.strip():
            out.append(Text(markdown=text))
        paragraph.clear()

    def flush_items() -> None:
        if len(items) >= FIELDS_MIN_ITEMS:
            flush_paragraph()
            out.append(Fields(items=tuple(items)))
        else:
            paragraph.extend(item_lines)
        items.clear()
        item_lines.clear()

    for line in prose:
        field_item = _field_item(line)
        if field_item is not None:
            items.append(field_item)
            item_lines.append(line)
            continue
        if items:
            flush_items()
        paragraph.append(line)
    if items:
        flush_items()
    flush_paragraph()
    return out


def _field_item(line: str) -> tuple[str, str] | None:
    m = _FIELD_ITEM_RE.match(line)
    if not m or not (m.group("inner") or m.group("sep")):
        return None
    label = m.group("label").strip()
    value = m.group("value").strip()
    if not label or not value or len(label) > 60 or len(value) > FIELDS_MAX_VALUE_CHARS:
        return None
    return label, value


def _plain_inline(text: str) -> str:
    t = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", r"\1", text or "")
    t = re.sub(r"(\*\*|__)(.+?)\1", r"\2", t)
    t = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"\1", t)
    t = re.sub(r"`([^`]+)`", r"\1", t)
    t = re.sub(r"~~(.+?)~~", r"\1", t)
    return t.replace("<br>", " ").replace("<br/>", " ").strip()


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value.replace(",", "").strip())
        except ValueError:
            return None
    else:
        return None
    return number if math.isfinite(number) else None


def _field_name(encodings: dict[str, Any], channel: str) -> str | None:
    spec = encodings.get(channel)
    if isinstance(spec, dict) and isinstance(spec.get("field"), str) and spec["field"]:
        return spec["field"]
    return None


def flint_chart(body: str) -> Chart | None:
    try:
        spec = json.loads(body)
    except ValueError:
        return None
    if not isinstance(spec, dict):
        return None
    data = spec.get("data")
    rows = data.get("values") if isinstance(data, dict) else None
    chart_spec = spec.get("chart_spec")
    if not isinstance(rows, list) or not rows or not isinstance(chart_spec, dict):
        return None
    kind = _FLINT_KIND.get(str(chart_spec.get("chartType", "")).strip().lower())
    encodings = chart_spec.get("encodings")
    if kind is None or not isinstance(encodings, dict):
        return None
    title = str(chart_spec.get("title") or "").strip()
    subtitle = str(chart_spec.get("subtitle") or "").strip()
    records = [r for r in rows if isinstance(r, dict)]
    if kind == "pie":
        pie = _pie_chart(title, records, encodings)
        return replace(pie, subtitle=subtitle) if pie is not None else None
    x = _field_name(encodings, "x")
    y = _field_name(encodings, "y")
    if not x or not y:
        return None
    color = _field_name(encodings, "color")
    categories: list[str] = []
    for r in records:
        c = str(r.get(x, ""))
        if c not in categories:
            categories.append(c)
    names: list[str] = []
    grid: dict[tuple[str, str], float] = {}
    for r in records:
        name = str(r.get(color, "")) if color else y
        if name not in names:
            names.append(name)
        v = _number(r.get(y))
        if v is not None:
            key = (name, str(r.get(x, "")))
            grid[key] = grid.get(key, 0.0) + v
    if not categories or not grid:
        return None
    series = tuple(Series(name=n, values=tuple(grid.get((n, c), 0.0) for c in categories)) for n in names)
    return Chart(title=title or y, kind=kind, categories=tuple(categories), series=series, subtitle=subtitle)


def _pie_chart(title: str, records: list[dict[str, Any]], encodings: dict[str, Any]) -> Chart | None:
    label = _field_name(encodings, "color") or _field_name(encodings, "x")
    size = _field_name(encodings, "size") or _field_name(encodings, "theta") or _field_name(encodings, "y")
    if not label or not size:
        return None
    categories: list[str] = []
    totals: dict[str, float] = {}
    for r in records:
        v = _number(r.get(size))
        if v is None or v <= 0:
            continue
        c = str(r.get(label, ""))
        if c not in totals:
            categories.append(c)
        totals[c] = totals.get(c, 0.0) + v
    if not categories:
        return None
    return Chart(
        title=title or size,
        kind="pie",
        categories=tuple(categories),
        series=(Series(name=size, values=tuple(totals[c] for c in categories)),),
    )


_EMPHASIS = frozenset("*_~`")
_TRAILING = frozenset("\"')]\u201d\u2019.!?\u2026*_~`")
_SENTENCE_END_RE = re.compile(r"[.!?\u2026][\"')\]\u201d\u2019]*$")
_SOURCE_MARKER_RE = re.compile(r"\[source:\s*(.+?)\]((?:[ \t]*\[[^\]\n]*\])*)[ \t]*$", re.IGNORECASE)
_CITATION_KINDS = frozenset({"table", "metric", "glossary", "document"})
_RECORD_KINDS = frozenset({"memory", "decision"})


def _strip_trailing(text: str) -> str:
    end = len(text)
    while end > 0 and text[end - 1] in _TRAILING:
        end -= 1
    return text[:end]


def split_headline(text: str, headline: str | None) -> tuple[str, str] | None:
    trimmed = (text or "").lstrip()
    wanted = _strip_trailing("".join(c for c in (headline or "").strip() if c not in _EMPHASIS)).strip()
    if not wanted:
        return None
    origin = [i for i, c in enumerate(trimmed) if c not in _EMPHASIS]
    plain = "".join(trimmed[i] for i in origin)
    if not plain.startswith(wanted):
        return None
    end = origin[len(wanted) - 1] + 1
    while end < len(trimmed) and trimmed[end] in _TRAILING:
        end += 1
    rest = trimmed[end:]
    at_boundary = rest == "" or rest[0].isspace()
    closes = (
        rest == ""
        or re.match(r"^[ \t]*\n", rest) is not None
        or _SENTENCE_END_RE.search(re.sub(r"[*_~`]+$", "", trimmed[:end])) is not None
    )
    if not at_boundary or not closes:
        return None
    return trimmed[:end], rest.strip()


def _claim_name(claim: Mapping[str, Any]) -> str:
    ref = str(claim.get("ref") or "")
    title = str(claim.get("title") or "").strip()
    if claim.get("kind") == "artifact":
        return title or ref or "Untitled artifact"
    if claim.get("kind") in _RECORD_KINDS:
        return title or ref
    return ref


def _claim_url(claim: Mapping[str, Any], web_base: str) -> str:
    ref = str(claim.get("ref") or "")
    encoded = quote(ref, safe="")
    kind = claim.get("kind")
    if kind == "table":
        path = f"/catalog/t/{encoded}"
    elif kind == "metric":
        path = f"/semantic-layer?tab=all_metrics&q={encoded}"
    elif kind == "glossary":
        path = f"/semantic-layer?tab=all_glossary&q={encoded}"
    elif kind == "document":
        path = str(claim.get("url") or "")
    else:
        path = ""
    if re.match(r"^https?://[^\s()<>]+$", path, re.IGNORECASE):
        return path
    if web_base and re.match(r"^/(?![/\\])[^\s()<>]*$", path):
        return f"{web_base.rstrip('/')}{path}"
    return ""


def link_sources(markdown: str, claims: list[Mapping[str, Any]], web_base: str = "") -> str:
    def line_with_link(line: str) -> str:
        match = _SOURCE_MARKER_RE.search(line)
        if not match:
            return line
        before = line[: match.start()].rstrip()
        if before.count("`") % 2 == 1:
            return line
        notes = match.group(2) or ""
        wanted = match.group(1).strip().strip("`")
        claim = next((c for c in claims if c.get("ref") == wanted), None)
        if claim is None or claim.get("kind") not in _CITATION_KINDS or not str(claim.get("ref") or "").strip():
            return f"{before}{notes}"
        name = re.sub(r"[\[\]]", "", _claim_name(claim))
        url = _claim_url(claim, web_base)
        return f"{before} {f'[{name}]({url})' if url else name}{notes}"

    return "\n".join(line_with_link(line) for line in markdown.split("\n"))


def _as_of(iso: str) -> str:
    try:
        at = datetime.fromisoformat(iso)
    except ValueError:
        return iso
    at = at.astimezone(UTC) if at.tzinfo else at.replace(tzinfo=UTC)
    return f"{at.day} {at:%b %Y, %H:%M} UTC"


def based_on(card: Mapping[str, Any], chooser: str) -> str:
    facts = [str(card.get("period") or "")]
    if card.get("compare"):
        facts.append(f"Compared with {card['compare']}")
    chosen: list[str] = []
    for item in card.get("filters") or []:
        text = str(item.get("text") or "") if isinstance(item, Mapping) else ""
        if not text:
            continue
        if item.get("origin") == "judgment":
            chosen.append(f"{chooser} chose: {text}")
        else:
            facts.append(text)
    if card.get("data_as_of"):
        facts.append(f"Data as of {_as_of(str(card['data_as_of']))}")
    lines = [f"Based on: {' · '.join(f for f in facts if f)}"]
    if chosen:
        lines.append(" · ".join(chosen))
    return "\n".join(lines)


def _linked(element: Element, claims: list[Mapping[str, Any]], web_base: str) -> Element:
    if isinstance(element, Text):
        return Text(markdown=link_sources(element.markdown, claims, web_base))
    if isinstance(element, Fields):
        return Fields(items=tuple((label, link_sources(value, claims, web_base)) for label, value in element.items))
    return element


def with_answer_card(
    card: ReplyCard,
    sources: Mapping[str, Any] | None,
    *,
    chooser: str | None = None,
    web_base: str = "",
    with_metric: bool = True,
) -> ReplyCard:
    answer = sources.get("card") if isinstance(sources, Mapping) else None
    if not isinstance(answer, Mapping) or not answer.get("value") or not answer.get("label"):
        return card
    claims = [c for c in sources.get("claims") or [] if isinstance(c, Mapping)] if sources else []
    elements = [_linked(e, claims, web_base) for e in card.elements]
    metric = Metric(
        label=str(answer["label"]),
        value=str(answer["value"]),
        period=str(answer.get("period") or ""),
        changes=tuple(p.strip() for p in str(answer.get("change") or "").split("|") if p.strip()),
    )
    head: list[Element] = []
    first = elements[0] if elements else None
    split = split_headline(first.markdown, answer.get("headline")) if isinstance(first, Text) else None
    if split is not None:
        headline, rest = split
        head = [Text(markdown=headline)]
        elements = ([Text(markdown=rest)] if rest else []) + elements[1:]
    shown = (metric,) if with_metric else ()
    return replace(card, elements=(*head, *shown, *elements, Note(text=based_on(answer, chooser or get_instance_brand_short()))))
