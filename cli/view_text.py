from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable
from typing import Any

VIEW_LANGUAGE = "agnes-view"
MAX_SOURCE = 120_000
MAX_ROWS = 50
MAX_DEPTH = 2

_FENCE_RE = re.compile(
    r"(^|\n)(`{3,}|~{3,})" + re.escape(VIEW_LANGUAGE) + r"[^\n]*\n(?P<body>[\s\S]*?)\n\2[ \t]*(?=\n|$)"
)

_CHART_TYPES = {
    "bar": "Bar Chart",
    "stacked": "Stacked Bar Chart",
    "line": "Line Chart",
    "area": "Area Chart",
    "pie": "Pie Chart",
}


def _text(value: Any, limit: int = 400) -> str:
    if value is None or isinstance(value, (dict, list)):
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return str(value).replace("\n", " ").strip()[:limit]


def _cell(value: Any) -> str:
    return _text(value).replace("|", "\\|")


def _records(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [row for row in value if isinstance(row, dict)]


def _strings(value: Any) -> list[str]:
    return [_text(item) for item in value if _text(item)] if isinstance(value, list) else []


def _table(headers: list[str], rows: Iterable[list[str]]) -> list[str]:
    every = list(rows)
    body = every[:MAX_ROWS]
    if not headers or not body:
        return []
    more = len(every) - len(body)
    return [
        "| " + " | ".join(_cell(h) for h in headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
        *("| " + " | ".join(_cell(c) for c in row) + " |" for row in body),
        *(["", f"_{more} more {'row' if more == 1 else 'rows'} not shown_"] if more > 0 else []),
    ]


def _metrics(block: dict[str, Any]) -> list[str]:
    lines = []
    for item in _records(block.get("items")):
        label = _text(item.get("label"), 120)
        value = _text(item.get("value"), 40)
        if not label or not value:
            continue
        unit = f" {_text(item.get('unit'), 16)}" if _text(item.get("unit")) else ""
        change = f" ({_text(item.get('change'), 60)})" if _text(item.get("change")) else ""
        basis = _text(item.get("basis"))
        flag = f" _{basis}_" if basis in ("calculated", "estimate", "unavailable") else ""
        lines.append(f"- **{label}:** {value}{unit}{change}{flag}")
    return lines


def _chart(block: dict[str, Any]) -> list[str]:
    kind = _CHART_TYPES.get(_text(block.get("kind")))
    x = _text(block.get("x"), 64)
    series = _strings(block.get("series"))
    rows = _records(block.get("data"))[:200]
    if not kind or not x or not series or not rows:
        return []
    split = _text(block.get("split"), 64)
    encodings: dict[str, Any] = {"x": {"field": x}, "y": {"field": series[0]}}
    if split:
        encodings["color"] = {"field": split}
        values = rows
    elif len(series) > 1:
        encodings["color"] = {"field": "series"}
        values = [{x: row.get(x), "series": name, series[0]: row.get(name)} for row in rows for name in series]
    else:
        values = rows
    if kind == "Pie Chart":
        encodings = {"color": {"field": x}, "size": {"field": series[0]}}
    spec = {
        "data": {"values": values},
        "chart_spec": {"chartType": kind, "title": _text(block.get("title"), 120), "encodings": encodings},
    }
    return ["```flint", json.dumps(spec, ensure_ascii=False), "```"]


def _chart_rows(block: dict[str, Any]) -> list[str]:
    x = _text(block.get("x"), 64)
    split = _text(block.get("split"), 64)
    keys = [key for key in (x, split, *_strings(block.get("series"))) if key]
    title = _text(block.get("title"), 120)
    rows = [[_text(row.get(key)) for key in keys] for row in _records(block.get("data"))]
    table = _table(keys, rows)
    return ([f"**{title}**", ""] if title and table else []) + table


def _has_table(blocks: Any) -> bool:
    return any(
        _text(block.get("type")) == "table"
        or any(_has_table(tab.get("blocks")) for tab in _records(block.get("tabs")))
        or _has_table(block.get("blocks"))
        for block in _records(blocks)
    )


def _data_table(block: dict[str, Any]) -> list[str]:
    columns = [c for c in _records(block.get("columns")) if _text(c.get("key"))]
    keys = [_text(c.get("key"), 64) for c in columns]
    headers = [_text(c.get("label"), 120) or key for c, key in zip(columns, keys, strict=True)]
    rows = [[_text(row.get(key)) for key in keys] for row in _records(block.get("rows"))]
    title = _text(block.get("title"), 120)
    return ([f"**{title}**", ""] if title else []) + _table(headers, rows)


def _list(block: dict[str, Any]) -> list[str]:
    lines = []
    for item in _records(block.get("items"))[:MAX_ROWS]:
        title = _text(item.get("title"), 120)
        if not title:
            continue
        href = _text(item.get("href"), 2000)
        name = f"[{title}]({href})" if href.startswith("https://") else title
        extra = " — ".join(part for part in (_text(item.get("subtitle")), _text(item.get("meta"))) if part)
        status = item.get("status")
        badge = (
            f" ({_text(status.get('label'), 40)})" if isinstance(status, dict) and _text(status.get("label")) else ""
        )
        lines.append(f"- {name}{badge}{f' — {extra}' if extra else ''}")
    return lines


def _checklist(block: dict[str, Any]) -> list[str]:
    return [
        f"- {'☑' if item.get('done') is True else '☐'} {_text(item.get('label'))}"
        for item in _records(block.get("items"))
        if _text(item.get("label"))
    ]


def _timeline(block: dict[str, Any]) -> list[str]:
    return [
        f"- **{_text(item.get('when'), 60)}** — {_text(item.get('title'))}"
        for item in _records(block.get("items"))
        if _text(item.get("title"))
    ]


def _steps(block: dict[str, Any]) -> list[str]:
    lines = []
    items = [item for item in _records(block.get("items")) if _text(item.get("title"))]
    for index, item in enumerate(items, start=1):
        detail = _text(item.get("detail"))
        lines.append(f"{index}. {_text(item.get('title'))}" + (f" — {detail}" if detail else ""))
    return lines


_PROGRESS = {"on_track": "on track", "at_risk": "at risk", "off_track": "off track", "done": "done"}


def _progress(block: dict[str, Any]) -> list[str]:
    lines = []
    for item in _records(block.get("items")):
        label = _text(item.get("label"), 120)
        value = item.get("value")
        if not label or not isinstance(value, (int, float)) or isinstance(value, bool):
            continue
        total = item.get("total")
        shown = (
            f"{value:g} of {total:g}"
            if isinstance(total, (int, float)) and not isinstance(total, bool)
            else f"{value:g}%"
        )
        status = _PROGRESS.get(_text(item.get("status")), "")
        lines.append(f"- **{label}:** {shown}{f', {status}' if status else ''}")
    return lines


def _compare(block: dict[str, Any]) -> list[str]:
    options = [o for o in _records(block.get("options")) if _text(o.get("name"))][:5]
    if len(options) < 2:
        return []
    names = [_text(o.get("name"), 120) + (" (recommended)" if o.get("recommended") is True else "") for o in options]
    rows: list[list[str]] = []
    if any(_text(o.get("summary")) for o in options):
        rows.append(["In short", *(_text(o.get("summary")) for o in options)])
    for criterion in _records(block.get("criteria")):
        key = _text(criterion.get("key"), 64)
        values: list[dict[str, Any]] = [v if isinstance(v := o.get("values"), dict) else {} for o in options]
        rows.append([_text(criterion.get("label"), 120) or key, *(_text(v.get(key)) for v in values)])
    for field, label in (("pros", "For"), ("cons", "Against")):
        if any(_strings(o.get(field)) for o in options):
            rows.append([label, *("; ".join(_strings(o.get(field))) for o in options)])
    return _table(["", *names], rows)


def _schedule(block: dict[str, Any]) -> list[str]:
    lines = []
    for day in _records(block.get("days")):
        date = _text(day.get("date"), 10)
        if not date:
            continue
        label = _text(day.get("label"), 40)
        lines.append(f"**{label + ', ' if label else ''}{date}**")
        items = _records(day.get("items"))
        if not items:
            lines.append("- Nothing planned")
        for item in items:
            time = _text(item.get("time"), 24)
            lines.append(f"- {time + ' ' if time else ''}{_text(item.get('title'))}")
        lines.append("")
    return lines


def _note(block: dict[str, Any]) -> list[str]:
    text = _text(block.get("text"), 600)
    return [f"> {text}"] if text else []


def _blocks(raws: Any, depth: int, charts: bool, skip_charts: bool = False) -> list[str]:
    out: list[str] = []
    for block in _records(raws)[:24]:
        kind = _text(block.get("type"))
        lines: list[str]
        if kind == "tabs" and depth < MAX_DEPTH:
            lines = []
            tabled = not charts and _has_table(block.get("tabs"))
            for tab in _records(block.get("tabs")):
                inner = _blocks(tab.get("blocks"), depth + 1, charts, tabled)
                if inner:
                    lines += [f"**{_text(tab.get('label'), 40)}**", "", *inner]
        elif kind == "section" and depth < MAX_DEPTH:
            lines = [f"**{_text(block.get('title'), 120)}**", "", *_blocks(block.get("blocks"), depth + 1, charts)]
        elif kind == "text":
            lines = [str(block.get("text") or "")[:4000]]
        elif kind == "chart" and not charts:
            lines = [] if skip_charts else _chart_rows(block)
        else:
            render: Callable[[dict[str, Any]], list[str]] | None = _RENDERERS.get(kind)
            lines = render(block) if render else []
        if any(line.strip() for line in lines):
            out += [*lines, ""]
    return out


_RENDERERS: dict[str, Callable[[dict[str, Any]], list[str]]] = {
    "metrics": _metrics,
    "chart": _chart,
    "table": _data_table,
    "list": _list,
    "checklist": _checklist,
    "timeline": _timeline,
    "steps": _steps,
    "progress": _progress,
    "compare": _compare,
    "schedule": _schedule,
    "note": _note,
}


def view_markdown(body: str, *, charts: bool = True) -> str:
    if len(body) > MAX_SOURCE:
        return ""
    try:
        view = json.loads(body)
    except ValueError:
        return ""
    if not isinstance(view, dict):
        return ""
    title = _text(view.get("title"), 120)
    lines = [f"### {title}", ""] if title else []
    lines += _blocks(view.get("blocks"), 0, charts)
    rendered = "\n".join(lines).strip()
    if rendered:
        return rendered
    return _text(view.get("summary"), 600)


def _shows_figures(blocks: Any) -> bool:
    return any(
        _text(block.get("type")) == "metrics"
        or any(_shows_figures(tab.get("blocks")) for tab in _records(block.get("tabs")))
        or _shows_figures(block.get("blocks"))
        for block in _records(blocks)
    )


def shows_figures(content: str) -> bool:
    if VIEW_LANGUAGE not in (content or ""):
        return False
    for match in _FENCE_RE.finditer(content):
        if not view_markdown(match.group("body")):
            continue
        try:
            view = json.loads(match.group("body"))
        except ValueError:
            continue
        if isinstance(view, dict) and _shows_figures(view.get("blocks")):
            return True
    return False


def has_view(content: str) -> bool:
    if VIEW_LANGUAGE not in (content or ""):
        return False
    return any(view_markdown(match.group("body")) for match in _FENCE_RE.finditer(content))


def views_to_markdown(content: str) -> str:
    if VIEW_LANGUAGE not in (content or ""):
        return content or ""
    return _FENCE_RE.sub(lambda m: f"{m.group(1)}{view_markdown(m.group('body'))}", content)
