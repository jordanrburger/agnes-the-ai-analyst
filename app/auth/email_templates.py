import html
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

_FONT_STACK = "Inter,-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
_MONO_STACK = "ui-monospace,'SF Mono',Menlo,Consolas,monospace"

_CANVAS = "#f3f4f8"
_CARD = "#ffffff"
_TINT = "#f3f4f8"
_INK = "#0f1115"
_TEXT = "#474c59"
_MUTED = "#6b7080"
_LINE = "#e7e8ee"
_BUTTON = "#111318"
_DEFAULT_ACCENT = "#4f46e5"
_ORB_PATH = "/static/img/agnes-orb.png"
_HEX_COLOUR = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
_PREHEADER_PAD = "&#847;&zwnj;&nbsp;" * 60

_DARK_CSS = (
    ":root{color-scheme:light dark;supported-color-schemes:light dark}"
    "@media (prefers-color-scheme: dark){"
    ".x-canvas{background:#0b0c10!important}"
    ".x-card{background:#15171c!important}"
    ".x-tint{background:#1d2027!important}"
    ".x-page{background:#2b2e38!important}"
    ".x-ink{color:#f2f3f6!important}"
    ".x-text{color:#c2c5cf!important}"
    ".x-muted,.x-muted a{color:#8f94a3!important}"
    ".x-rule{border-color:#262931!important}"
    ".x-btn{background:#f2f3f6!important}"
    ".x-btn a{color:#0f1115!important}"
    ".x-btn2{background:#262931!important}"
    ".x-btn2 a{color:#f2f3f6!important}"
    ".x-line{background:#2c2f38!important}"
    ".x-ok{background:#11291b!important;color:#86efac!important}"
    ".x-warn{background:#33250f!important;color:#ffcf8a!important}"
    ".x-danger{background:#351515!important;color:#fca5a5!important}"
    "}"
    "[data-ogsc] .x-ink{color:#f2f3f6!important}"
    "[data-ogsc] .x-text{color:#c2c5cf!important}"
    "[data-ogsc] .x-muted{color:#8f94a3!important}"
    "[data-ogsb] .x-canvas{background:#0b0c10!important}"
    "[data-ogsb] .x-card{background:#15171c!important}"
    "[data-ogsb] .x-page{background:#2b2e38!important}"
    "[data-ogsb] .x-tint,[data-ogsb] .x-btn2{background:#1d2027!important}"
)

_MOBILE_CSS = (
    "@media only screen and (max-width:600px){"
    ".x-outer{padding:16px 10px 28px!important}"
    ".x-pad{padding:26px 22px 4px!important}"
    ".x-pad2{padding:0 22px 26px!important}"
    ".x-fall{padding:18px 22px 22px!important}"
    ".x-head{padding:4px 14px 14px!important}"
    ".x-foot{padding:20px 14px 0!important}"
    ".x-h1{font-size:22px!important;line-height:1.3!important}"
    ".x-inst{display:none!important}"
    ".x-btns,.x-btns tbody,.x-btns tr{display:block!important;width:100%!important}"
    ".x-btns td.x-btncell{display:block!important;width:100%!important;margin:0 0 10px!important;text-align:center!important}"
    ".x-btns td.x-btncell a{display:block!important}"
    ".x-btns td.x-gap{display:none!important}"
    ".x-code{font-size:30px!important;letter-spacing:8px!important}"
    "}"
)


def _esc(value: str) -> str:
    return html.escape(value, quote=True)


def _strong(value: str) -> str:
    return f'<strong class="x-ink" style="color:{_INK};font-weight:600;">{_esc(value)}</strong>'


def _instance_name() -> str:
    # Lazy import — this module sits on the auth import path and
    # ``app.instance_config`` is not (same convention as ``_common.py``).
    from app.instance_config import get_instance_name

    return get_instance_name()


def _brand() -> str:
    from app.instance_config import get_instance_brand

    return get_instance_brand()


def _connect_step_enabled() -> bool:
    from app.instance_config import get_connect_page_enabled

    return get_connect_page_enabled()


def _accent() -> str:
    from app.instance_config import get_theme_css_overrides

    value = str(get_theme_css_overrides().get("--ds-primary") or "").strip()
    if not _HEX_COLOUR.match(value):
        return _DEFAULT_ACCENT
    if len(value) == 4:
        value = "#" + "".join(c * 2 for c in value[1:])
    return value.lower()


def _luminance(colour: str) -> float:
    def channel(index: int) -> float:
        c = int(colour[index : index + 2], 16) / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * channel(1) + 0.7152 * channel(3) + 0.0722 * channel(5)


def _on_accent(colour: str) -> str:
    return "#ffffff" if 1.05 / (_luminance(colour) + 0.05) >= 4.5 else _INK


def _link_host(link: str) -> str:
    try:
        return urlsplit(link).hostname or "this server"
    except ValueError:
        return "this server"


def human_ttl(ttl: timedelta) -> str:
    """``timedelta`` → the phrase the emails print ("7 days", "24 hours", "1 hour").

    Derived from the same constants that enforce expiry (``SETUP_TOKEN_TTL``,
    ``RESET_TOKEN_TTL``, ``MAGIC_LINK_EXPIRY``) so the copy can't drift from
    the actual cutoff.
    """
    total_seconds = int(ttl.total_seconds())
    days, rem = divmod(total_seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    # A single day reads better as "24 hours" for a token cutoff, so days
    # only from 2 up.
    if days >= 2 and not hours and not minutes:
        return f"{days} days"
    total_hours = days * 24 + hours
    if total_hours and not minutes:
        return "1 hour" if total_hours == 1 else f"{total_hours} hours"
    total_minutes = total_hours * 60 + minutes
    return "1 minute" if total_minutes == 1 else f"{total_minutes} minutes"


def human_moment(moment: datetime) -> str:
    at = moment.astimezone(UTC)
    return f"{at:%a} {at.day} {at:%b %Y}, {at:%H:%M} UTC"


@dataclass(frozen=True)
class Text:
    plain: str
    rich: str


@dataclass(frozen=True)
class Steps:
    items: Sequence[str]


@dataclass(frozen=True)
class Facts:
    rows: Sequence[tuple[str, str]]


@dataclass(frozen=True)
class Card:
    title: str
    kind: str = ""
    snippet: str = ""
    meta: str = ""
    visual: str = "doc"
    image: str = ""


@dataclass(frozen=True)
class Calendar:
    moment: datetime
    title: str
    detail: str = ""


@dataclass(frozen=True)
class Quote:
    author: str
    text: str = ""
    detail: str = ""


@dataclass(frozen=True)
class Code:
    value: str


@dataclass(frozen=True)
class Notice:
    text: str
    tone: str = "ok"


Block = Text | Steps | Facts | Card | Quote | Code | Notice | Calendar

_TONES = {
    "ok": ("#e7f6ee", "#166534", "x-ok"),
    "warn": ("#fff4e5", "#8a4b00", "x-warn"),
    "danger": ("#fdecec", "#991b1b", "x-danger"),
}


def human_day(moment: datetime) -> str:
    at = moment.astimezone(UTC)
    return f"{at:%a} {at.day} {at:%b %Y}"


def days_phrase(days: int) -> str:
    if days <= 0:
        return "today"
    return "tomorrow" if days == 1 else f"in {days} days"


def _initials(name: str) -> str:
    parts = name.replace("@", " ").split()
    return "".join(part[0] for part in parts[:2]).upper() or "?"


_AVATAR_HUES = (
    ("#e0e7ff", "#3730a3"),
    ("#d1fae5", "#065f46"),
    ("#fef3c7", "#92400e"),
    ("#fce7f3", "#9d174d"),
    ("#e0f2fe", "#075985"),
    ("#ede9fe", "#5b21b6"),
    ("#ffedd5", "#9a3412"),
    ("#ccfbf1", "#115e59"),
)


@dataclass(frozen=True)
class _Theme:
    accent: str
    mark_url: str
    initial: str


def _mix(colour: str, weight: float) -> str:
    channels = [int(colour[i : i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(c * weight + 255 * (1 - weight)):02x}" for c in channels)


def _origin(link: str | None) -> str:
    if not link:
        return ""
    try:
        parts = urlsplit(link)
    except ValueError:
        return ""
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme in ("http", "https") and parts.netloc else ""


def _instance_origin() -> str:
    from app.auth.public_url import pinned_public_base_url, shareable_origin

    return _origin(pinned_public_base_url() or shareable_origin())


def agent_avatar_url(agent: Mapping[str, Any]) -> str:
    from app.agent_avatar import GLASS_COLORS, GLASS_SHAPES
    from app.agent_looks import avatars_enabled, look_for_agent

    origin = _instance_origin()
    if not origin or not avatars_enabled():
        return ""
    try:
        look = look_for_agent(agent, allow_ai=False) or {}
    except Exception:
        return ""
    colour, shape = look.get("colour"), look.get("shape")
    if colour not in GLASS_COLORS or shape not in GLASS_SHAPES:
        return ""
    return f"{origin}/static/img/agent-avatars/{colour}-{shape}.png"


def _mark_url() -> str:
    from app.instance_config import get_instance_logo_svg

    origin = _instance_origin()
    if not origin or get_instance_logo_svg():
        return ""
    return origin + _ORB_PATH


def _theme() -> _Theme:
    accent = _accent()
    return _Theme(accent, _mark_url(), _esc(_brand().strip()[:1].upper() or "A"))


def _hue(name: str) -> tuple[str, str]:
    return _AVATAR_HUES[sum(ord(c) for c in name) % len(_AVATAR_HUES)]


def _circle(content: str, size: int, background: str, ink: str, radius: int | None = None, weight: int = 600) -> str:
    r = size // 2 if radius is None else radius
    return (
        f'<table role="presentation" cellpadding="0" cellspacing="0"><tr><td width="{size}" height="{size}" '
        f'align="center" valign="middle" bgcolor="{background}" style="width:{size}px;height:{size}px;'
        f"background-color:{background};border-radius:{r}px;color:{ink};font-size:{round(size * 0.38)}px;"
        f'font-weight:{weight};line-height:{size}px;text-align:center;font-family:{_FONT_STACK};">{content}</td></tr></table>'
    )


def _avatar(name: str, size: int = 40) -> str:
    background, ink = _hue(name)
    return _circle(_esc(_initials(name)), size, background, ink)


def _mark(theme: _Theme, size: int) -> str:
    if theme.mark_url:
        return (
            f'<img src="{_esc(theme.mark_url)}" width="{size}" height="{size}" alt="" '
            f'style="display:block;width:{size}px;height:{size}px;border:0;border-radius:{size // 2}px;">'
        )
    return _circle(theme.initial, size, theme.accent, _on_accent(theme.accent), radius=round(size * 0.28), weight=700)


def _object(content: str, padding: str = "16px 18px") -> str:
    return (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:4px 0 20px;"><tr>'
        f'<td class="x-tint" bgcolor="{_TINT}" style="background-color:{_TINT};border-radius:14px;padding:{padding};">'
        f"{content}</td></tr></table>"
    )


def _eyebrow(label: str) -> str:
    return (
        f'<p class="x-muted" style="margin:0 0 8px;font-size:12px;line-height:1.4;font-weight:600;letter-spacing:.06em;'
        f'text-transform:uppercase;color:{_MUTED};">{_esc(label)}</p>'
    )


def _line(width: str, colour: str, height: int = 5, css: str = "x-line") -> str:
    return (
        f'<table role="presentation" cellpadding="0" cellspacing="0" width="{width}" style="margin:0 0 6px;"><tr>'
        f'<td class="{css}" height="{height}" bgcolor="{colour}" style="height:{height}px;line-height:{height}px;'
        f'font-size:0;background-color:{colour};border-radius:3px;">&nbsp;</td></tr></table>'
    )


def _bars(theme: _Theme, heights: Sequence[int], width: int, gap: int, fill: bool = False) -> str:
    last = len(heights) - 1
    cell_width = f'width="{round(100 / len(heights))}%" ' if fill else ""
    bar_width = "100%" if fill else str(width)
    cells = "".join(
        f'<td valign="bottom" {cell_width}style="padding:0 {0 if i == last else gap}px 0 0;">'
        f'<table role="presentation" cellpadding="0" cellspacing="0" width="{bar_width}"><tr>'
        f'<td height="{h}" bgcolor="{c}" style="height:{h}px;line-height:{h}px;font-size:0;background-color:{c};'
        f'border-radius:3px 3px 1px 1px;">&nbsp;</td></tr></table></td>'
        for i, (h, c) in enumerate(
            (h, theme.accent if i == last else _mix(theme.accent, 0.2 + 0.035 * i)) for i, h in enumerate(heights)
        )
    )
    return f'<table role="presentation" cellpadding="0" cellspacing="0" width="{"100%" if fill else ""}"><tr>{cells}</tr></table>'


def _page_tile(theme: _Theme, size: int = 56) -> str:
    return (
        f'<table role="presentation" cellpadding="0" cellspacing="0" width="{size}"><tr>'
        f'<td class="x-page" bgcolor="#ffffff" style="background-color:#ffffff;border-radius:9px;padding:9px 8px 8px;">'
        f"{_line('70%', theme.accent, 5, '')}{_line('100%', '#dcdee6')}"
        f"{_bars(theme, (8, 13, 10, 17), 6, 3)}</td></tr></table>"
    )


def _text_html(block: Text, theme: _Theme) -> str:
    return f'<p class="x-text" style="margin:0 0 16px;font-size:16px;line-height:1.6;color:{_TEXT};">{block.rich}</p>'


def _steps_html(block: Steps, theme: _Theme) -> str:
    rows = "".join(
        f'<tr><td valign="top" width="36" style="padding:0 0 14px;">'
        f"{_circle(str(number), 24, _TINT, _INK)}</td>"
        f'<td valign="top" class="x-text" style="padding:2px 0 14px;font-size:16px;line-height:1.5;color:{_TEXT};">'
        f"{_esc(item)}</td></tr>"
        for number, item in enumerate(block.items, 1)
    )
    return f'<table role="presentation" cellpadding="0" cellspacing="0" style="margin:4px 0 10px;">{rows}</table>'


def _facts_html(block: Facts, theme: _Theme) -> str:
    rows = "".join(
        f'<tr><td class="x-muted x-rule" valign="top" style="padding:10px 20px 10px 0;border-top:1px solid {_LINE};'
        f'font-size:14px;line-height:1.5;color:{_MUTED};white-space:nowrap;">{_esc(label)}</td>'
        f'<td class="x-ink x-rule" valign="top" style="padding:10px 0;border-top:1px solid {_LINE};font-size:14px;'
        f'line-height:1.5;color:{_INK};word-break:break-word;">{_esc(value)}</td></tr>'
        for label, value in block.rows
    )
    return f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 18px;">{rows}</table>'


def _agent_avatar(name: str, image: str, theme: _Theme, size: int) -> str:
    if image:
        return (
            f'<img src="{_esc(image)}" width="{size}" height="{size}" alt="" '
            f'style="display:block;width:{size}px;height:{size}px;border:0;">'
        )
    return _circle(
        _esc(_initials(name)), size, _mix(theme.accent, 0.14), theme.accent, radius=round(size * 0.3), weight=700
    )


def _row(visual: str, body: str, width: int) -> str:
    return _object(
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>'
        f'<td width="{width}" valign="middle" style="padding:0 14px 0 0;">{visual}</td>'
        f'<td valign="middle">{body}</td></tr></table>'
    )


def _name(text: str) -> str:
    return (
        f'<p class="x-ink" style="margin:0;font-size:16px;line-height:1.4;font-weight:600;color:{_INK};">'
        f"{_esc(text)}</p>"
    )


def _small(text: str, top: int = 2) -> str:
    return (
        f'<p class="x-muted" style="margin:{top}px 0 0;font-size:13px;line-height:1.45;color:{_MUTED};">'
        f"{_esc(text)}</p>"
    )


def _card_html(block: Card, theme: _Theme) -> str:
    snippet = (
        f'<p class="x-text" style="margin:4px 0 0;font-size:14px;line-height:1.5;color:{_TEXT};">{_esc(block.snippet)}</p>'
        if block.snippet
        else ""
    )
    meta = _small(block.meta, 6) if block.meta else ""
    if block.visual == "agent":
        size = 56 if block.image else 44
        visual = _agent_avatar(block.title, block.image, theme, size)
        return _row(visual, f"{_name(block.title)}{_small(block.kind or 'Agent')}{snippet}{meta}", size)
    return _row(_page_tile(theme, 52), f"{_name(block.title)}{snippet}{meta}", 52)


def _calendar_html(block: Calendar, theme: _Theme) -> str:
    at = block.moment.astimezone(UTC)
    month = f"{at:%b}".upper()
    tile = (
        f'<table role="presentation" cellpadding="0" cellspacing="0" width="48"><tr><td class="x-page" align="center" '
        f'bgcolor="#ffffff" style="background-color:#ffffff;border-radius:10px;padding:5px 0 6px;">'
        f'<p style="margin:0;font-size:10px;line-height:12px;font-weight:700;letter-spacing:.1em;color:{theme.accent};">'
        f"{month}</p>"
        f'<p class="x-ink" style="margin:1px 0 0;font-size:20px;line-height:22px;font-weight:600;color:{_INK};">'
        f"{at.day}</p></td></tr></table>"
    )
    return _row(tile, f"{_name(block.title)}{_small(block.detail) if block.detail else ''}", 48)


def _quote_html(block: Quote, theme: _Theme) -> str:
    detail = _small(block.detail, 0) if block.detail else ""
    message = (
        f'<p class="x-ink" style="margin:8px 0 0;font-size:16px;line-height:1.5;color:{_INK};white-space:pre-wrap;">'
        f"{_esc(block.text)}</p>"
        if block.text
        else ""
    )
    head = (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>'
        f'<td width="36" valign="middle" style="padding:0 12px 0 0;">{_avatar(block.author, 36)}</td>'
        f'<td valign="middle"><p class="x-ink" style="margin:0;font-size:15px;line-height:1.35;font-weight:600;'
        f'color:{_INK};">{_esc(block.author)}</p>{detail}</td></tr></table>'
    )
    return _object(f"{head}{message}", "14px 16px")


def _code_html(block: Code, theme: _Theme) -> str:
    return _object(
        f'<p class="x-ink x-code" style="margin:0;font-family:{_MONO_STACK};font-size:32px;line-height:1.2;'
        f'font-weight:600;letter-spacing:10px;color:{_INK};text-align:center;">{_esc(block.value)}</p>',
        "18px 16px",
    )


def _notice_html(block: Notice, theme: _Theme) -> str:
    background, ink, css = _TONES[block.tone]
    return (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 18px;"><tr>'
        f'<td class="{css}" bgcolor="{background}" style="background-color:{background};color:{ink};border-radius:12px;'
        f'padding:12px 16px;font-size:15px;line-height:1.5;font-weight:500;">{_esc(block.text)}</td></tr></table>'
    )


def _badge_html(badge: tuple[str, str] | None) -> str:
    if not badge:
        return ""
    label, tone = badge
    background, ink, css = _TONES[tone]
    return (
        f'<p style="margin:0 0 14px;"><span class="{css}" style="display:inline-block;background-color:{background};'
        f'color:{ink};border-radius:999px;padding:4px 12px;font-size:13px;font-weight:600;line-height:1.4;">'
        f"{_esc(label)}</span></p>"
    )


_BLOCK_HTML = {
    Text: _text_html,
    Steps: _steps_html,
    Facts: _facts_html,
    Card: _card_html,
    Quote: _quote_html,
    Code: _code_html,
    Notice: _notice_html,
    Calendar: _calendar_html,
}


def _block_html(block: Block, theme: _Theme) -> str:
    return _BLOCK_HTML[type(block)](block, theme)  # type: ignore[operator]


def _block_text(block: Block) -> str:
    if isinstance(block, Text):
        return block.plain
    if isinstance(block, Steps):
        return "What happens next:\n" + "\n".join(f"{n}. {item}" for n, item in enumerate(block.items, 1))
    if isinstance(block, Facts):
        return "\n".join(f"{label}: {value}" for label, value in block.rows)
    if isinstance(block, Card):
        return "\n".join(part for part in (block.kind, block.title, block.snippet, block.meta) if part)
    if isinstance(block, Quote):
        who = f"{block.author} ({block.detail})" if block.detail else block.author
        return f"{who}:\n{block.text}" if block.text else who
    if isinstance(block, Code):
        return block.value
    if isinstance(block, Calendar):
        return "\n".join(part for part in (block.title, block.detail) if part)
    return block.text


def _button_html(label: str, url: str, *, primary: bool) -> str:
    if primary:
        background, ink, css = _BUTTON, "#ffffff", "x-btn"
    else:
        background, ink, css = "#eceef3", _INK, "x-btn2"
    return (
        f'<td class="x-btncell {css}" bgcolor="{background}" align="center" '
        f'style="background-color:{background};border-radius:999px;">'
        f'<a href="{_esc(url)}" target="_blank" style="display:inline-block;padding:14px 26px;font-family:{_FONT_STACK};'
        f'font-size:15px;line-height:20px;font-weight:600;color:{ink};text-decoration:none;border-radius:999px;">'
        f"{_esc(label)}</a></td>"
    )


def _render(
    *,
    instance_name: str,
    preheader: str,
    heading: str,
    blocks: Sequence[Block],
    why: str,
    kind: str = "",
    cta_label: str | None = None,
    cta_url: str | None = None,
    secondary: tuple[str, str] | None = None,
    validity: str | None = None,
    expiry_note: str | None = None,
    badge: tuple[str, str] | None = None,
    host: str | None = None,
) -> tuple[str, str]:
    brand = _brand()
    theme = _theme()
    validity_line = expiry_note or (f"This link works once and expires in {validity}." if validity else "")
    same = brand.strip().casefold() == instance_name.strip().casefold()
    signature = (f"{brand}, your AI analyst" if same else f"{brand} is the AI analyst at {instance_name}") + (
        f" · {host}" if host else ""
    )

    text_parts = [*([badge[0]] if badge else []), heading, *filter(None, (_block_text(block) for block in blocks))]
    if cta_label and cta_url:
        text_parts.append(f"{cta_label}:\n{cta_url}")
    if secondary:
        text_parts.append(f"{secondary[0]}:\n{secondary[1]}")
    if validity_line:
        text_parts.append(validity_line)
    text_parts.extend(["--", why, signature])
    body_text = "\n\n".join(text_parts) + "\n"

    actions = ""
    fallback = ""
    if cta_label and cta_url:
        buttons = _button_html(cta_label, cta_url, primary=True)
        if secondary:
            buttons += '<td class="x-gap" width="10" style="font-size:0;line-height:0;">&nbsp;</td>'
            buttons += _button_html(*secondary, primary=False)
        actions = (
            f'<table role="presentation" class="x-btns" cellpadding="0" cellspacing="0" style="margin:10px 0 0;">'
            f"<tr>{buttons}</tr></table>"
        )
        url = _esc(cta_url)
        fallback = (
            f'<tr><td class="x-fall x-rule" style="padding:18px 40px 24px;border-top:1px solid {_LINE};">'
            f'<p class="x-muted" style="margin:0;font-size:12px;line-height:1.55;color:{_MUTED};word-break:break-all;">'
            f"Button not working? Open "
            f'<a class="x-muted" href="{url}" target="_blank" style="color:{_MUTED};text-decoration:underline;">{url}</a></p>'
            f"</td></tr>"
        )
    if validity_line:
        actions += (
            f'<p class="x-muted" style="margin:16px 0 0;font-size:14px;line-height:1.5;color:{_MUTED};">'
            f"{_esc(validity_line)}</p>"
        )

    kind_cell = (
        f'<td align="right" valign="middle" class="x-muted" style="font-size:13px;font-weight:500;color:{_MUTED};">'
        f"{_esc(kind)}</td>"
        if kind
        else ""
    )
    inst_html = (
        ""
        if same
        else f'<span class="x-muted x-inst" style="font-weight:400;color:{_MUTED};">&nbsp;·&nbsp;{_esc(instance_name)}</span>'
    )
    body_html = f"""\
<!doctype html>
<html lang="en" xmlns:o="urn:schemas-microsoft-com:office:office">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="x-apple-disable-message-reformatting">
<meta name="format-detection" content="telephone=no,address=no,email=no,date=no,url=no">
<meta name="color-scheme" content="light dark">
<meta name="supported-color-schemes" content="light dark">
<title>{_esc(heading)}</title>
<!--[if mso]><noscript><xml><o:OfficeDocumentSettings><o:PixelsPerInch>96</o:PixelsPerInch></o:OfficeDocumentSettings></xml></noscript><![endif]-->
<style>{_DARK_CSS}{_MOBILE_CSS}body{{margin:0;padding:0;width:100%;-webkit-text-size-adjust:100%;-ms-text-size-adjust:100%}}table{{border-collapse:collapse}}</style>
</head>
<body class="x-canvas" style="margin:0;padding:0;background-color:{_CANVAS};">
<div style="display:none;font-size:1px;line-height:1px;max-height:0;max-width:0;opacity:0;overflow:hidden;mso-hide:all;">{_esc(preheader)}{_PREHEADER_PAD}</div>
<div role="article" aria-roledescription="email" aria-label="{_esc(heading)}" lang="en">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" class="x-canvas" bgcolor="{_CANVAS}" style="background-color:{_CANVAS};">
  <tr>
    <td align="center" class="x-outer" style="padding:36px 16px 44px;">
      <!--[if mso]><table role="presentation" width="560" align="center" cellpadding="0" cellspacing="0"><tr><td><![endif]-->
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;width:100%;font-family:{_FONT_STACK};">
        <tr>
          <td class="x-head" style="padding:0 6px 18px;">
            <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
              <td width="38" valign="middle">{_mark(theme, 28)}</td>
              <td valign="middle" class="x-ink" style="font-size:15px;font-weight:600;letter-spacing:-0.1px;color:{_INK};">{_esc(brand)}{inst_html}</td>
              {kind_cell}
            </tr></table>
          </td>
        </tr>
        <tr>
          <td class="x-card" bgcolor="{_CARD}" style="background-color:{_CARD};border-radius:20px;box-shadow:0 1px 2px rgba(15,17,21,.04);">
            <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
              <tr>
                <td class="x-pad" style="padding:34px 40px 4px;">
                  {_badge_html(badge)}<h1 class="x-ink x-h1" style="margin:0 0 14px;font-size:26px;line-height:1.25;font-weight:600;letter-spacing:-0.5px;color:{_INK};">{_esc(heading)}</h1>
                </td>
              </tr>
              <tr>
                <td class="x-pad2" style="padding:0 40px 34px;">
                  {"".join(_block_html(block, theme) for block in blocks)}
                  {actions}
                </td>
              </tr>
              {fallback}
            </table>
          </td>
        </tr>
        <tr>
          <td class="x-foot" style="padding:24px 6px 0;">
            <p class="x-muted" style="margin:0;font-size:13px;line-height:1.6;color:{_MUTED};">{_esc(why)}</p>
            <p class="x-muted" style="margin:8px 0 0;font-size:13px;line-height:1.6;color:{_MUTED};">{_esc(signature)}</p>
          </td>
        </tr>
      </table>
      <!--[if mso]></td></tr></table><![endif]-->
    </td>
  </tr>
</table>
</div>
</body>
</html>
"""
    return body_text, body_html


def compose_email(
    *,
    preheader: str,
    heading: str,
    blocks: Sequence[Block],
    why: str,
    cta: tuple[str, str] | None = None,
    secondary: tuple[str, str] | None = None,
    expiry_note: str | None = None,
    badge: tuple[str, str] | None = None,
    kind: str = "",
) -> tuple[str, str]:
    return _render(
        instance_name=_instance_name(),
        preheader=preheader,
        heading=heading,
        blocks=blocks,
        why=why,
        cta_label=cta[0] if cta else None,
        cta_url=cta[1] if cta else None,
        secondary=secondary,
        expiry_note=expiry_note,
        badge=badge,
        kind=kind,
        host=_link_host(cta[1]) if cta else None,
    )


def _connect_step(name: str) -> str:
    return f"Connect {name} to Claude or another AI tool you use. We walk you through it."


def invite_email(
    email: str,
    link: str,
    ttl: timedelta,
    *,
    inviter: str | None = None,
    self_requested: bool = False,
) -> tuple[str, str, str]:
    name = _instance_name()
    connect = _connect_step_enabled()
    who = "" if self_requested else _one_line(inviter or "", 120)
    if self_requested:
        subject = f"Set up your {name} account"
        heading = "Finish setting up your account"
        intro = Text(
            f"You asked for a link to set a password for {email}.",
            f"You asked for a link to set a password for {_strong(email)}.",
        )
        why = (
            "Someone asked for a setup link for this address. If it wasn't you, ignore this email. "
            "Nothing changes until a password is set."
        )
    else:
        subject = f"{who} invited you to {name}" if who else f"You've been invited to {name}"
        heading = subject
        intro = Text(
            f"Set a password for {email} to activate your account.",
            f"Set a password for {_strong(email)} to activate your account.",
        )
        why = (
            f"{who or 'An administrator'} invited {email} to {name}. Not expecting this? You can ignore it. "
            f"No account is active until a password is set."
        )
    blocks: list[Block] = [intro]
    if connect:
        blocks.append(Steps(["Set a password.", _connect_step(_brand())]))
    body_text, body_html = _render(
        instance_name=name,
        kind="Account" if self_requested else "Invitation",
        preheader=(
            f"Set a password, then connect {_brand()} to Claude or another AI tool you use."
            if connect
            else "Set a password to activate your account."
        ),
        heading=heading,
        blocks=blocks,
        cta_label="Set a password",
        cta_url=link,
        validity=human_ttl(ttl),
        why=why,
        host=_link_host(link),
    )
    return subject, body_text, body_html


def sign_in_invite_email(
    email: str, link: str, door_label: str | None, *, inviter: str | None = None
) -> tuple[str, str, str]:
    name = _instance_name()
    connect = _connect_step_enabled()
    action = f"Sign in with {door_label}" if door_label else "Sign in"
    who = _one_line(inviter or "", 120)
    subject = f"{who} invited you to {name}" if who else f"You've been invited to {name}"
    blocks: list[Block] = [
        Text(
            f"Your account is ready. {action} as {email}.",
            f"Your account is ready. {_esc(action)} as {_strong(email)}.",
        ),
    ]
    if connect:
        blocks.append(Steps([f"{action}.", _connect_step(_brand())]))
    body_text, body_html = _render(
        instance_name=name,
        kind="Invitation",
        preheader=(
            f"{action}, then connect {_brand()} to Claude or another AI tool you use."
            if connect
            else f"{action} to get started."
        ),
        heading=subject,
        blocks=blocks,
        cta_label=action,
        cta_url=link,
        why=f"{who or 'An administrator'} invited {email} to {name}. Not expecting this? You can ignore it.",
        host=_link_host(link),
    )
    return subject, body_text, body_html


def reset_email(email: str, link: str, ttl: timedelta, *, reset_by: str | None = None) -> tuple[str, str, str]:
    name = _instance_name()
    who = _one_line(reset_by or "", 120)
    if who:
        subject = f"Choose a new {name} password"
        heading = "Choose a new password"
        preheader = f"{who} sent you a link to choose a new password."
        intro = Text(
            f"{who} sent a link to choose a new password for {email}. Nothing about how you sign in changes until you do.",
            f"{_strong(who)} sent a link to choose a new password for {_strong(email)}. "
            "Nothing about how you sign in changes until you do.",
        )
        why = f"An admin at {name} asked you to choose a new password. Questions? Ask {who}."
    else:
        subject = f"Reset your {name} password"
        heading = "Reset your password"
        preheader = f"Choose a new password. The link expires in {human_ttl(ttl)}."
        intro = Text(
            f"Choose a new password for {email}.",
            f"Choose a new password for {_strong(email)}.",
        )
        why = (
            "Someone asked to reset the password for this account. If it wasn't you, ignore this email. "
            "Your password stays the same."
        )
    body_text, body_html = _render(
        instance_name=name,
        kind="Password",
        preheader=preheader,
        heading=heading,
        blocks=[intro],
        cta_label="Choose a new password",
        cta_url=link,
        validity=human_ttl(ttl),
        why=why,
        host=_link_host(link),
    )
    return subject, body_text, body_html


def magic_link_email(email: str, link: str, ttl: timedelta) -> tuple[str, str, str]:
    """Magic-link sign-in → ``(subject, body_text, body_html)``."""
    name = _instance_name()
    validity = human_ttl(ttl)
    body_text, body_html = _render(
        instance_name=name,
        kind="Sign-in",
        preheader=f"Your one-time sign-in link. It expires in {validity}.",
        heading=f"Sign in to {name}",
        blocks=[
            Text(
                f"Use this link to sign in as {email}.",
                f"Use this button to sign in as {_strong(email)}.",
            )
        ],
        cta_label="Sign in",
        cta_url=link,
        validity=validity,
        why="Someone asked for a sign-in link for this address. If it wasn't you, ignore this email.",
        host=_link_host(link),
    )
    return f"Sign in to {name}", body_text, body_html


def doctor_test_email() -> tuple[str, str, str]:
    name = _instance_name()
    intro = (
        "This is a test from the new-instance deployment doctor. Every email people get from this "
        "instance uses this layout, so check that it looks right in your mail app, in light and dark mode."
    )
    body_text, body_html = _render(
        instance_name=name,
        kind="Test",
        preheader="Outgoing email works. Every email people get looks like this one.",
        heading=f"Outgoing email works on {name}",
        blocks=[Text(intro, _esc(intro)), Facts([("Sent at", human_moment(datetime.now(UTC)))])],
        why=f"An admin of {name} sent this test.",
    )
    return f"Test email from {name}", body_text, body_html


def _one_line(value: str, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _short_title(value: str, limit: int = 40) -> str:
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


def artifact_guest_invite_email(
    *, inviter: str, title: str, link: str, expires_at: datetime, can_comment: bool
) -> tuple[str, str, str]:
    """Artifact guest invitation → ``(subject, body_text, body_html)``. Carries no code or token: the guest asks
    for a one-time code on the sign-in page the link opens."""
    name = _instance_name()
    who = _one_line(inviter, 120) or "Someone"
    document = _one_line(title, 120) or "Untitled"
    until = human_moment(expires_at)
    can = "Read and comment" if can_comment else "Read"
    subject = f"{who} shared “{document}” with you"
    body_text, body_html = _render(
        instance_name=name,
        kind="Shared with you",
        preheader=f"{can} until {until}.",
        heading=subject,
        blocks=[
            Card(title=document, kind="Shared document", meta=f"Shared by {who} from {name}"),
            Facts([("You can", can), ("Until", until), ("Note", f"{who} can see when you've read it")]),
            Steps(["Open the link.", "We email a sign-in code to this address.", "Enter the code to read."]),
        ],
        cta_label=f"Open “{_short_title(document)}”",
        cta_url=link,
        why=f"{who} invited this address to one item at {_link_host(link)}. Not expecting this? You can ignore it.",
        host=_link_host(link),
    )
    return subject, body_text, body_html
