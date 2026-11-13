from __future__ import annotations

from app.chat.reply_cards import Chart, Table

TEXT_TABLE_MAX_ROWS = 30
TEXT_TABLE_CELL_CHARS = 24
CHART_MAX_CATEGORIES = 25
CHART_BAR_WIDTH = 20
SPARK_MAX_POINTS = 60
_SPARK = "▁▂▃▄▅▆▇█"
_EIGHTHS = " ▏▎▍▌▋▊▉"


def plain_cell(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def fmt_number(value: float) -> str:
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
    cats = [plain_cell(c, TEXT_TABLE_CELL_CHARS) for c in chart.categories]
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
        num_width = max((len(fmt_number(v)) for pairs in shown for _, v in pairs), default=0)
        for s, pairs in zip(chart.series, shown):
            if multi:
                lines.append(plain_cell(s.name, 40))
            for label, v in pairs:
                bar = _bar(v, top).ljust(CHART_BAR_WIDTH)
                lines.append(f"{'  ' if multi else ''}{label.ljust(width)}  {bar}  {fmt_number(v).rjust(num_width)}")
    else:
        names = [plain_cell(s.name, TEXT_TABLE_CELL_CHARS) for s in chart.series]
        width = _label_width(names)
        for name, s in zip(names, chart.series):
            lines.append(
                f"{name.ljust(width)}  {_spark(s.values)}  {fmt_number(min(s.values))} – {fmt_number(max(s.values))}"
            )
        if cats:
            lines.append(f"{''.ljust(width)}  {cats[0]} → {cats[-1]}")
        more = 0
    if more:
        lines.append(f"… +{more} more")
    return "\n".join(lines)


def table_text(table: Table) -> str:
    rows = [table.headers] + list(table.rows[:TEXT_TABLE_MAX_ROWS])
    cols = len(table.headers)
    cells = [[plain_cell(r[i] if i < len(r) else "", TEXT_TABLE_CELL_CHARS) for i in range(cols)] for r in rows]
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
