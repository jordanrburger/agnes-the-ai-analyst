"""Copy + rendering for the account emails (invites, password reset, magic link,
artifact guest invite, deployment-doctor test).

One shared layout, built from a small set of blocks, so every email carries the
same shape: the instance mark and name above a card, a heading that says who
did what, short body blocks (paragraphs, numbered next steps, label/value
facts), one primary button, the link validity, a plain-URL fallback, and a
footer that says why the email arrived. Each builder returns
``(subject, body_text, body_html)`` — the plaintext part is rendered from the
same blocks as the HTML part, and ``app.auth._common.send_smtp_email`` sends
them as ``multipart/alternative``.

The HTML is email-safe on purpose: nested tables, inline styles, a system font
stack, no images and no external resources — nothing for a mail client to
block, which also keeps the spam score down. Colors are literal hex because
email clients have no CSS variables. The primary button is near-black ink with
white text (AA in light and dark); a ``prefers-color-scheme: dark`` block
re-colors the frame for mail apps that honor it, and every other app keeps the
light palette.

Everything interpolated into the HTML goes through :func:`_esc` — the
recipient address is caller-supplied text and the instance name is
operator-supplied config, neither is markup.
"""

import html
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

_FONT_STACK = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
_MONO_STACK = "ui-monospace,'SF Mono',Menlo,Consolas,monospace"

_CANVAS = "#f4f5f8"
_CARD = "#ffffff"
_INK = "#0e1020"
_TEXT = "#3d4256"
_MUTED = "#6b7085"
_LINE = "#e6e8ef"
_LINK = "#4338ca"
_TINT = "#f2f3f8"

_DARK_CSS = (
    ":root{color-scheme:light dark;supported-color-schemes:light dark}"
    "@media (prefers-color-scheme: dark){"
    ".x-canvas{background:#0f1117!important}"
    ".x-card{background:#181a23!important}"
    ".x-ink{color:#eef0f6!important}"
    ".x-text{color:#c3c6d4!important}"
    ".x-muted{color:#9095a8!important}"
    ".x-line{border-color:#2a2d38!important}"
    ".x-btn{background:#eef0f6!important}"
    ".x-btn a{color:#0e1020!important}"
    ".x-link{color:#a5b4fc!important}"
    ".x-mark{background:#eef0f6!important;color:#0e1020!important}"
    ".x-tint{background:#22252f!important}"
    ".x-btn2{border-color:#3a3e4c!important}"
    ".x-btn2 a{color:#eef0f6!important}"
    ".x-ok{background:#12301f!important;color:#86efac!important}"
    ".x-warn{background:#3a2a12!important;color:#ffcf8a!important}"
    ".x-danger{background:#3b1717!important;color:#fca5a5!important}"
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
    """``datetime`` → "Wed 9 Dec 2026, 14:00 UTC", the one date format every email uses."""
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


@dataclass(frozen=True)
class Quote:
    author: str
    text: str


@dataclass(frozen=True)
class Code:
    value: str


@dataclass(frozen=True)
class Notice:
    text: str
    tone: str = "ok"


Block = Text | Steps | Facts | Card | Quote | Code | Notice

_TONES = {
    "ok": ("#e7f6ee", "#166534", "x-ok"),
    "warn": ("#fff4e5", "#8a4b00", "x-warn"),
    "danger": ("#fdecec", "#991b1b", "x-danger"),
}


def human_day(moment: datetime) -> str:
    """``datetime`` → "Sat 21 Nov 2026", for deadlines that fall on a whole day."""
    at = moment.astimezone(UTC)
    return f"{at:%a} {at.day} {at:%b %Y}"


def days_phrase(days: int) -> str:
    """Whole days until something happens → "today", "tomorrow", "in 3 days"."""
    if days <= 0:
        return "today"
    return "tomorrow" if days == 1 else f"in {days} days"


def _initials(name: str) -> str:
    parts = name.replace("@", " ").split()
    return "".join(part[0] for part in parts[:2]).upper() or "?"


def _tinted(inner: str, padding: str = "16px 18px", extra_style: str = "") -> str:
    return (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 20px;"><tr>'
        f'<td class="x-tint" style="background-color:{_TINT};border-radius:12px;padding:{padding};{extra_style}">'
        f"{inner}</td></tr></table>"
    )


def _text_html(block: Text) -> str:
    return f'<p class="x-text" style="margin:0 0 16px;font-size:15px;line-height:1.6;color:{_TEXT};">{block.rich}</p>'


def _steps_html(block: Steps) -> str:
    rows = "".join(
        f'<tr><td width="32" valign="top" style="padding:0 10px 10px 0;">'
        f'<div class="x-line x-muted" style="width:22px;height:22px;border-radius:11px;border:1px solid {_LINE};'
        f'color:{_MUTED};font-size:12px;font-weight:600;line-height:22px;text-align:center;">{number}</div></td>'
        f'<td valign="top" class="x-text" style="padding:2px 0 10px;font-size:14px;line-height:1.5;color:{_TEXT};">'
        f"{_esc(item)}</td></tr>"
        for number, item in enumerate(block.items, 1)
    )
    return (
        f'<p class="x-muted" style="margin:4px 0 10px;font-size:12px;font-weight:600;letter-spacing:.4px;'
        f'text-transform:uppercase;color:{_MUTED};">What happens next</p>'
        f'<table role="presentation" cellpadding="0" cellspacing="0" style="margin:0 0 12px;">{rows}</table>'
    )


def _facts_html(block: Facts) -> str:
    rows = "".join(
        f'<tr><td class="x-muted" valign="top" style="padding:6px 16px 6px 0;font-size:13px;color:{_MUTED};'
        f'white-space:nowrap;">{_esc(label)}</td>'
        f'<td class="x-ink" style="padding:6px 0;font-size:14px;color:{_INK};">{_esc(value)}</td></tr>'
        for label, value in block.rows
    )
    return f'<table role="presentation" cellpadding="0" cellspacing="0" style="margin:0 0 20px;">{rows}</table>'


def _card_html(block: Card) -> str:
    rows = ""
    if block.kind:
        rows += (
            f'<p class="x-muted" style="margin:0 0 4px;font-size:12px;font-weight:600;letter-spacing:.4px;'
            f'text-transform:uppercase;color:{_MUTED};">{_esc(block.kind)}</p>'
        )
    rows += (
        f'<p class="x-ink" style="margin:0;font-size:16px;line-height:1.4;font-weight:600;color:{_INK};">'
        f"{_esc(block.title)}</p>"
    )
    if block.snippet:
        rows += (
            f'<p class="x-text" style="margin:6px 0 0;font-size:14px;line-height:1.55;color:{_TEXT};">'
            f"{_esc(block.snippet)}</p>"
        )
    if block.meta:
        rows += f'<p class="x-muted" style="margin:8px 0 0;font-size:13px;color:{_MUTED};">{_esc(block.meta)}</p>'
    return _tinted(rows)


def _quote_html(block: Quote) -> str:
    avatar = (
        f'<td width="38" valign="top" style="padding-right:10px;"><div class="x-mark" style="width:28px;height:28px;'
        f"border-radius:14px;background-color:{_INK};color:#ffffff;font-size:11px;font-weight:700;line-height:28px;"
        f'text-align:center;">{_esc(_initials(block.author))}</div></td>'
    )
    body = (
        f'<td valign="top"><p class="x-ink" style="margin:0 0 4px;font-size:14px;font-weight:600;color:{_INK};">'
        f"{_esc(block.author)}</p>"
        f'<p class="x-text" style="margin:0;font-size:15px;line-height:1.55;color:{_TEXT};white-space:pre-wrap;">'
        f"{_esc(block.text)}</p></td>"
    )
    return _tinted(
        f'<table role="presentation" cellpadding="0" cellspacing="0"><tr>{avatar}{body}</tr></table>', "14px 16px"
    )


def _code_html(block: Code) -> str:
    return _tinted(
        f'<span class="x-ink" style="font-family:{_MONO_STACK};font-size:30px;font-weight:600;letter-spacing:8px;'
        f'color:{_INK};">{_esc(block.value)}</span>',
        "18px",
        "text-align:center;",
    )


def _notice_html(block: Notice) -> str:
    background, ink, css = _TONES[block.tone]
    return (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:0 0 20px;"><tr>'
        f'<td class="{css}" style="background-color:{background};color:{ink};border-radius:10px;padding:12px 14px;'
        f'font-size:14px;line-height:1.5;">{_esc(block.text)}</td></tr></table>'
    )


def _badge_html(badge: tuple[str, str] | None) -> str:
    if not badge:
        return ""
    label, tone = badge
    background, ink, css = _TONES[tone]
    return (
        f'<p style="margin:0 0 12px;"><span class="{css}" style="display:inline-block;background-color:{background};'
        f'color:{ink};border-radius:999px;padding:3px 10px;font-size:12px;font-weight:600;">{_esc(label)}</span></p>'
    )


_BLOCK_HTML = {
    Text: _text_html,
    Steps: _steps_html,
    Facts: _facts_html,
    Card: _card_html,
    Quote: _quote_html,
    Code: _code_html,
    Notice: _notice_html,
}


def _block_html(block: Block) -> str:
    return _BLOCK_HTML[type(block)](block)  # type: ignore[operator]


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
        return f"{block.author}:\n{block.text}"
    if isinstance(block, Code):
        return block.value
    return block.text


def _button_html(label: str, url: str, *, primary: bool) -> str:
    if primary:
        cell = f'class="x-btn" style="background-color:{_INK};border-radius:10px;"'
        link_style = "padding:12px 22px;color:#ffffff;"
    else:
        cell = f'class="x-btn2" style="border:1px solid {_LINE};border-radius:10px;"'
        link_style = f"padding:11px 20px;color:{_INK};"
    return (
        f"<td {cell}>"
        f'<a href="{_esc(url)}" style="display:inline-block;{link_style}font-family:{_FONT_STACK};'
        f'font-size:15px;font-weight:600;text-decoration:none;">{_esc(label)}</a></td>'
    )


def _render(
    *,
    instance_name: str,
    preheader: str,
    heading: str,
    blocks: Sequence[Block],
    why: str,
    cta_label: str | None = None,
    cta_url: str | None = None,
    secondary: tuple[str, str] | None = None,
    validity: str | None = None,
    expiry_note: str | None = None,
    badge: tuple[str, str] | None = None,
    host: str | None = None,
) -> tuple[str, str]:
    """Shared layout → ``(body_text, body_html)``."""
    validity_line = expiry_note or (f"This link works once and expires in {validity}." if validity else "")
    footer_host = f"{instance_name} · {host}" if host else instance_name

    text_parts = [*([badge[0]] if badge else []), heading, *(_block_text(block) for block in blocks)]
    if cta_label and cta_url:
        text_parts.append(f"{cta_label}:\n{cta_url}")
    if secondary:
        text_parts.append(f"{secondary[0]}:\n{secondary[1]}")
    if validity_line:
        text_parts.append(validity_line)
    text_parts.extend(["--", why, footer_host])
    body_text = "\n\n".join(text_parts) + "\n"

    cta_html = ""
    if cta_label and cta_url:
        buttons = _button_html(cta_label, cta_url, primary=True)
        if secondary:
            buttons += '<td width="10"></td>' + _button_html(*secondary, primary=False)
        cta_html = (
            f'<table role="presentation" cellpadding="0" cellspacing="0" style="margin:4px 0 0;"><tr>{buttons}'
            f"</tr></table>"
        )
        if validity_line:
            cta_html += (
                f'<p class="x-muted" style="margin:14px 0 0;font-size:13px;color:{_MUTED};">{_esc(validity_line)}</p>'
            )
        url = _esc(cta_url)
        cta_html += (
            f'<p class="x-muted" style="margin:14px 0 0;font-size:12px;line-height:1.5;color:{_MUTED};">'
            f"Button not working? Paste this into your browser:<br>"
            f'<a class="x-link" href="{url}" style="color:{_LINK};word-break:break-all;">{url}</a></p>'
        )

    mark = _esc(instance_name.strip()[:1].upper() or "A")
    body_html = f"""\
<!doctype html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta name="supported-color-schemes" content="light dark">
<style>{_DARK_CSS}</style>
</head>
<body class="x-canvas" style="margin:0;padding:0;background-color:{_CANVAS};">
<span style="display:none;max-height:0;overflow:hidden;opacity:0;">{_esc(preheader)}</span>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" class="x-canvas" style="background-color:{_CANVAS};">
  <tr>
    <td align="center" style="padding:28px 12px;">
      <table role="presentation" width="560" cellpadding="0" cellspacing="0" style="max-width:560px;width:100%;">
        <tr>
          <td style="padding:0 4px 14px;font-family:{_FONT_STACK};">
            <table role="presentation" cellpadding="0" cellspacing="0"><tr>
              <td><div class="x-mark" style="width:26px;height:26px;border-radius:7px;background-color:{_INK};color:#ffffff;font-size:13px;font-weight:700;line-height:26px;text-align:center;">{mark}</div></td>
              <td class="x-ink" style="padding-left:9px;font-size:14px;font-weight:600;color:{_INK};">{_esc(instance_name)}</td>
            </tr></table>
          </td>
        </tr>
        <tr>
          <td class="x-card" style="background-color:{_CARD};border-radius:16px;padding:32px 32px 28px;font-family:{_FONT_STACK};">
            {_badge_html(badge)}<h1 class="x-ink" style="margin:0 0 12px;font-size:22px;line-height:1.3;font-weight:700;color:{_INK};">{_esc(heading)}</h1>
            {"".join(_block_html(block) for block in blocks)}{cta_html}
          </td>
        </tr>
        <tr>
          <td style="padding:18px 8px 0;font-family:{_FONT_STACK};">
            <p class="x-muted" style="margin:0;font-size:12px;line-height:1.6;color:{_MUTED};">{_esc(why)}</p>
            <p class="x-muted" style="margin:8px 0 0;font-size:12px;color:{_MUTED};">{_esc(footer_host)}</p>
          </td>
        </tr>
      </table>
    </td>
  </tr>
</table>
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
) -> tuple[str, str]:
    """Any notification email in the shared layout → ``(body_text, body_html)``.

    ``cta`` and ``secondary`` are ``(label, absolute url)``; the footer's host
    comes from the primary button's url.
    """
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
    """Account-setup invitation → ``(subject, body_text, body_html)``.

    ``self_requested`` is the person asking for their own setup link (the
    "Request access" form); otherwise an admin created the account, named by
    ``inviter`` when known.
    """
    name = _instance_name()
    connect = _connect_step_enabled()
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
        who = _one_line(inviter or "", 120)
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
        )
    ]
    if connect:
        blocks.append(Steps([f"{action}.", _connect_step(_brand())]))
    body_text, body_html = _render(
        instance_name=name,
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
    """Password reset → ``(subject, body_text, body_html)``.

    ``reset_by`` names the admin who reset the password; without it the person
    asked for the reset themselves.
    """
    name = _instance_name()
    who = _one_line(reset_by or "", 120)
    if who:
        subject = f"Choose a new {name} password"
        heading = "Choose a new password"
        preheader = f"{who} reset your password."
        intro = Text(
            f"{who} reset the password for {email}. Choose a new one to sign in again.",
            f"{_strong(who)} reset the password for {_strong(email)}. Choose a new one to sign in again.",
        )
        why = f"An admin at {name} reset your password. Questions? Ask {who}."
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
    """Deployment-doctor test message → ``(subject, body_text, body_html)``, in the real layout."""
    name = _instance_name()
    intro = (
        "This is a test from the new-instance deployment doctor. Every email people get from this "
        "instance uses this layout, so check that it looks right in your mail app, in light and dark mode."
    )
    body_text, body_html = _render(
        instance_name=name,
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
        preheader=f"{can} until {until}.",
        heading=subject,
        blocks=[
            Text(
                f"{who} shared it with you from {name}.",
                f"{_strong(who)} shared it with you from {_strong(name)}.",
            ),
            Facts([("You can", can), ("Until", until), ("Note", f"{who} can see when you've read it")]),
            Steps(["Open the link.", "We email a sign-in code to this address.", "Enter the code to read."]),
        ],
        cta_label=f"Open “{_short_title(document)}”",
        cta_url=link,
        why=f"{who} invited this address to one item at {_link_host(link)}. Not expecting this? You can ignore it.",
        host=_link_host(link),
    )
    return subject, body_text, body_html
