from __future__ import annotations

import functools
import io
import logging
import math
from pathlib import Path
from xml.sax.saxutils import escape

from PIL import Image, ImageFont

from app.chat.reply_cards import Chart

logger = logging.getLogger(__name__)

WIDTH = 760
ZOOM = 2
PAD = 28
FONT_FAMILY = "Lato"
FONTS_DIR = Path(__file__).parent / "fonts"
FONT_FILES = (FONTS_DIR / "Lato-Regular.ttf", FONTS_DIR / "Lato-Bold.ttf")

BACKGROUND = "#1a1d21"
CARD = "#222529"
BORDER = "#383a3e"
TEXT = "#e8e8e8"
MUTED = "#9a9b9e"
GRID = "#2e3034"
ACCENT = "#1d9bd1"
BAR = "#8b8d91"
TRACK = "#2f3236"
CALLOUT = "#0f2a3a"
SERIES = ("#1d9bd1", "#e0a03a", "#3fae7a", "#b07ad1", "#e05d6f", "#8b8d91")
SLICES = ("#1d9bd1", "#8b8d91", "#5c5f63", "#3fae7a", "#b07ad1", "#e0a03a", "#e05d6f", "#4a5fc1")

HBAR_MAX_ROWS = 20
LINE_MAX_SERIES = len(SERIES)
LINE_MAX_POINTS = 120
SMOOTH_MAX_POINTS = 12
AXIS_LABEL_GAP = 16
PIE_MAX_SLICES = len(SLICES)
LABEL_MAX_CHARS = 26
TITLE_MAX_CHARS = 60
SUBTITLE_MAX_CHARS = 40
CHAR_WIDTH = 0.6


def _clip(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


@functools.lru_cache(maxsize=16)
def _font(size: float, bold: bool) -> ImageFont.FreeTypeFont | None:
    try:
        return ImageFont.truetype(str(FONT_FILES[1 if bold else 0]), size)
    except OSError:
        logger.warning("chart font not loadable; estimating text widths", exc_info=True)
        return None


def _text_width(text: str, size: float, *, bold: bool = False) -> float:
    font = _font(size, bold)
    if font is None:
        return len(text) * size * CHAR_WIDTH
    return float(font.getlength(text))


def compact_number(value: float, precision: int = 3) -> str:
    magnitude = abs(value)
    for divisor, suffix in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if magnitude >= divisor:
            scaled = value / divisor
            digits = f"{scaled:.{precision}g}" if abs(scaled) < 10 ** (precision - 1) else f"{scaled:.0f}"
            return f"{digits}{suffix}"
    if float(value).is_integer():
        return f"{value:,.0f}"
    return f"{value:.{precision}g}"


def tick_labels(ticks: list[float]) -> list[str]:
    for precision in range(3, 10):
        labels = [compact_number(t, precision) for t in ticks]
        if len(set(labels)) == len(labels):
            return labels
    return [f"{t:,.6g}" for t in ticks]


def _text(
    x: float,
    y: float,
    content: str,
    *,
    size: float = 15,
    fill: str = TEXT,
    bold: bool = False,
    anchor: str = "start",
) -> str:
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" font-family="{FONT_FAMILY}" font-size="{size}" '
        f'font-weight="{700 if bold else 400}" fill="{fill}" text-anchor="{anchor}">{escape(content)}</text>'
    )


def _card(height: float, chart: Chart, body: str) -> str:
    title = _clip(chart.title, TITLE_MAX_CHARS)
    subtitle = _clip(chart.subtitle, SUBTITLE_MAX_CHARS)
    head = _text(PAD, 46, title, size=22, bold=True)
    if subtitle:
        head += _text(WIDTH - PAD, 46, subtitle, size=17, fill=MUTED, anchor="end")
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{height:.0f}" '
        f'viewBox="0 0 {WIDTH} {height:.0f}">'
        f'<rect width="{WIDTH}" height="{height:.0f}" fill="{BACKGROUND}"/>'
        f'<rect x="1" y="1" width="{WIDTH - 2}" height="{height - 2:.0f}" rx="14" fill="{CARD}" stroke="{BORDER}"/>'
        f"{head}{body}</svg>"
    )


def _hbars_svg(chart: Chart) -> str | None:
    if len(chart.series) != 1 or not chart.categories or len(chart.categories) > HBAR_MAX_ROWS:
        return None
    values = list(chart.series[0].values)
    labels = [_clip(c, LABEL_MAX_CHARS) for c in chart.categories]
    top_value = max(values, default=0.0)
    if top_value <= 0:
        return None
    highlight = values.index(top_value)
    row, top = 44, 84
    label_width = min(260.0, max(60.0, max(_text_width(lb, 17) for lb in labels) + 24))
    value_width = max(_text_width(compact_number(v), 17) for v in values) + 24
    x0, x1 = PAD + label_width, WIDTH - PAD - value_width
    body = []
    for i, (label, value) in enumerate(zip(labels, values)):
        y = top + i * row
        lead = i == highlight
        width = max(12.0, (x1 - x0) * max(value, 0.0) / top_value)
        body.append(_text(PAD, y + 6, label, size=17, fill=TEXT if lead else MUTED, bold=lead))
        body.append(f'<rect x="{x0:.1f}" y="{y - 6}" width="{x1 - x0:.1f}" height="12" rx="6" fill="{TRACK}"/>')
        body.append(
            f'<rect x="{x0:.1f}" y="{y - 6}" width="{width:.1f}" height="12" rx="6" fill="{ACCENT if lead else BAR}"/>'
        )
        body.append(_text(WIDTH - PAD, y + 6, compact_number(value), size=17, bold=lead, anchor="end"))
    return _card(top + row * len(values) + 18, chart, "".join(body))


def _smooth_path(xs: list[float], ys: list[float]) -> str:
    parts = [f"M{xs[0]:.1f},{ys[0]:.1f}"]
    n = len(xs)
    if n > SMOOTH_MAX_POINTS:
        return " ".join(parts + [f"L{x:.1f},{y:.1f}" for x, y in zip(xs[1:], ys[1:])])
    slopes = [(ys[i + 1] - ys[i]) / (xs[i + 1] - xs[i]) for i in range(n - 1)]
    tangents = [slopes[0]] + [
        0.0 if slopes[i - 1] * slopes[i] <= 0 else 2 / (1 / slopes[i - 1] + 1 / slopes[i]) for i in range(1, n - 1)
    ]
    tangents.append(slopes[-1])
    for i in range(1, n):
        h = (xs[i] - xs[i - 1]) / 3
        c1 = (xs[i - 1] + h, ys[i - 1] + tangents[i - 1] * h)
        c2 = (xs[i] - h, ys[i] - tangents[i] * h)
        parts.append(f"C{c1[0]:.1f},{c1[1]:.1f} {c2[0]:.1f},{c2[1]:.1f} {xs[i]:.1f},{ys[i]:.1f}")
    return " ".join(parts)


def _axis_label_boxes(xs: list[float], labels: list[str], recent_from: int) -> list[tuple[float | None, float, float]]:
    boxes: list[tuple[float, float]] = []
    for i, (x, label) in enumerate(zip(xs, labels)):
        width = _text_width(label, 16, bold=i >= recent_from)
        start = min(max(x - width / 2, PAD), WIDTH - PAD - width)
        boxes.append((start, start + width))
    last = len(boxes) - 1
    chosen = [last]
    for i in range(last):
        start, end = boxes[i]
        if all(end + AXIS_LABEL_GAP <= boxes[j][0] or boxes[j][1] + AXIS_LABEL_GAP <= start for j in chosen):
            chosen.append(i)
    keep = set(chosen)
    return [(xs[i] if i in keep else None, boxes[i][0], boxes[i][1]) for i in range(len(boxes))]


def _line_svg(chart: Chart) -> str | None:
    points = len(chart.categories)
    if not chart.series or len(chart.series) > LINE_MAX_SERIES or points < 2 or points > LINE_MAX_POINTS:
        return None
    multi = len(chart.series) > 1
    top = 104 if multi else 84
    bottom = top + 186
    right = WIDTH - 40.0
    every = [v for s in chart.series for v in s.values]
    filled = chart.kind == "area"
    low, high = min(every), max(every)
    if filled:
        low = min(0.0, low)
    span = high - low or abs(high) * 0.1 or 1.0
    high += span * 0.15
    if not filled:
        low -= span * 0.15
        if min(every) >= 0:
            low = max(low, 0.0)
    ticks = [low + (3 - k) * (high - low) / 3 for k in range(4)]
    ticks = [0.0 if abs(t) < (high - low) * 1e-9 else t for t in ticks]
    tick_text = tick_labels(ticks)
    left = PAD + max(_text_width(t, 13) for t in tick_text) + 14
    xs = [left + i * (right - left) / (points - 1) for i in range(points)]

    def y_of(value: float) -> float:
        return bottom - (value - low) / (high - low) * (bottom - top)

    body = []
    for k in range(4):
        y = top + k * (bottom - top) / 3
        body.append(f'<line x1="{left}" x2="{right}" y1="{y:.1f}" y2="{y:.1f}" stroke="{GRID}"/>')
        body.append(_text(PAD, y + 5, tick_text[k], size=13, fill=MUTED))
    if multi:
        x = float(PAD)
        for i, s in enumerate(chart.series):
            name = _clip(s.name, 24)
            body.append(f'<rect x="{x:.1f}" y="64" width="12" height="12" rx="3" fill="{SERIES[i]}"/>')
            body.append(_text(x + 18, 75, name, size=15, fill=MUTED))
            x += 18 + _text_width(name, 15) + 22
    for i, s in reversed(list(enumerate(chart.series))):
        ys = [y_of(v) for v in s.values]
        path = _smooth_path(xs, ys)
        color = SERIES[i]
        if filled:
            gradient = f"fill{i}"
            body.append(
                f'<defs><linearGradient id="{gradient}" x1="0" x2="0" y1="0" y2="1">'
                f'<stop offset="0" stop-color="{color}" stop-opacity="{0.4 if not multi else 0.22}"/>'
                f'<stop offset="1" stop-color="{color}" stop-opacity="0.03"/></linearGradient></defs>'
            )
            body.append(f'<path d="{path} L{xs[-1]:.1f},{bottom} L{xs[0]:.1f},{bottom} Z" fill="url(#{gradient})"/>')
        body.append(f'<path d="{path}" fill="none" stroke="{color}" stroke-width="3" stroke-linecap="round"/>')
    lead = chart.series[0]
    end_y = y_of(lead.values[-1])
    body.append(
        f'<circle cx="{xs[-1]:.1f}" cy="{end_y:.1f}" r="6" fill="{SERIES[0]}" stroke="{CARD}" stroke-width="3"/>'
    )
    callout = f"{_clip(chart.categories[-1], 16)} · {compact_number(lead.values[-1])}"
    callout_width = _text_width(callout, 16, bold=True) + 28
    above = end_y - 52 >= top - 24
    bx = max(left, xs[-1] - callout_width - (14 if above else 20))
    by = end_y - 52 if above else end_y - 17
    body.append(
        f'<rect x="{bx:.1f}" y="{by:.1f}" width="{callout_width:.1f}" height="34" rx="8" '
        f'fill="{CALLOUT}" stroke="{SERIES[0]}"/>'
    )
    body.append(_text(bx + callout_width / 2, by + 23, callout, size=16, bold=True, anchor="middle"))
    labels = [_clip(c, 12) for c in chart.categories]
    recent_from = points - max(1, points // 4)
    for i, (placed, start, _end) in enumerate(_axis_label_boxes(xs, labels, recent_from)):
        if placed is None:
            continue
        recent = i >= recent_from
        body.append(_text(start, bottom + 34, labels[i], size=16, fill=TEXT if recent else MUTED, bold=recent))
    return _card(bottom + 60, chart, "".join(body))


def _pie_svg(chart: Chart) -> str | None:
    if not chart.series:
        return None
    pairs = [(c, v) for c, v in zip(chart.categories, chart.series[0].values) if v > 0]
    if not pairs:
        return None
    pairs.sort(key=lambda p: p[1], reverse=True)
    if len(pairs) > PIE_MAX_SLICES:
        rest = sum(v for _, v in pairs[PIE_MAX_SLICES - 1 :])
        pairs = pairs[: PIE_MAX_SLICES - 1] + [("Other", rest)]
    total = sum(v for _, v in pairs)
    legend_top, legend_row = 110, 40
    height = max(250, legend_top + legend_row * len(pairs))
    cx, cy, outer, inner = 120.0, 84 + (height - 84) / 2 - 8, 72.0, 46.0
    body = []
    start = -math.pi / 2
    for i, (label, value) in enumerate(pairs):
        end = start + value / total * 2 * math.pi
        color = SLICES[i]
        y = legend_top + i * legend_row
        if len(pairs) == 1:
            body.append(
                f'<circle cx="{cx}" cy="{cy:.1f}" r="{(outer + inner) / 2}" fill="none" '
                f'stroke="{color}" stroke-width="{outer - inner}"/>'
            )
        else:
            gap = min(0.025, (end - start) / 4)
            a0, a1 = start + gap, end - gap
            large = 1 if a1 - a0 > math.pi else 0

            def at(radius: float, angle: float) -> str:
                return f"{cx + radius * math.cos(angle):.2f},{cy + radius * math.sin(angle):.2f}"

            body.append(
                f'<path d="M{at(outer, a0)} A{outer},{outer} 0 {large} 1 {at(outer, a1)} '
                f'L{at(inner, a1)} A{inner},{inner} 0 {large} 0 {at(inner, a0)} Z" fill="{color}"/>'
            )
        body.append(f'<rect x="250" y="{y - 11}" width="12" height="12" rx="3" fill="{color}"/>')
        body.append(_text(274, y, _clip(label, 40), size=18))
        body.append(_text(WIDTH - PAD, y, f"{value / total:.0%}", size=18, bold=True, anchor="end"))
        start = end
    return _card(height, chart, "".join(body))


def chart_svg(chart: Chart) -> str | None:
    if chart.kind == "pie":
        return _pie_svg(chart)
    if chart.kind == "bar":
        return _hbars_svg(chart)
    return _line_svg(chart)


def chart_png(chart: Chart, *, zoom: float = ZOOM, colors: int = 0) -> bytes | None:
    svg = chart_svg(chart)
    if svg is None:
        return None
    try:
        import resvg_py
    except ImportError:
        logger.warning("resvg-py is not installed; charts stay native in Slack")
        return None
    try:
        data = resvg_py.svg_to_bytes(
            svg_string=svg,
            font_files=[str(f) for f in FONT_FILES],
            zoom=zoom,
        )
    except Exception:
        logger.warning("chart image render failed for %r", chart.title, exc_info=True)
        return None
    return _palette_png(bytes(data), colors) if colors else bytes(data)


def _palette_png(png: bytes, colors: int) -> bytes:
    with Image.open(io.BytesIO(png)) as image:
        paletted = image.convert("RGB").quantize(colors=colors, method=Image.Quantize.MEDIANCUT)
    out = io.BytesIO()
    paletted.save(out, "PNG", optimize=True)
    return out.getvalue()


def chart_alt_text(chart: Chart, limit: int = 1900) -> str:
    parts = []
    for s in chart.series:
        points = ", ".join(f"{c}: {compact_number(v)}" for c, v in zip(chart.categories, s.values))
        parts.append(f"{s.name}: {points}" if len(chart.series) > 1 else points)
    return _clip(f"{chart.title}. " + "; ".join(parts), limit)
