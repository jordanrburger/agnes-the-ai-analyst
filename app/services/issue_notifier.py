"""Operator mirror for issue reports: one ``{"text": ...}`` post per report.

The record in ``issue_reports`` is the source of truth; this is the copy that
lets a team start recording problems in the chat channel they already watch.
``issues.webhook_url`` (env ``AGNES_ISSUES_WEBHOOK_URL``) is deliberately a
different key from ``notifications.alert_webhook_url``: user reports would
drown watchdog and sync alerts. The URL is operator configuration, so it
takes the same posture as the alert webhook (no SSRF pinning); a
user-supplied URL must never reach this function — route it through
``app/chat/webhook_delivery.py`` instead.
"""

from __future__ import annotations

import html
import logging
import os
from urllib.parse import urlsplit

from services.telegram_bot.sender import post_webhook
from src.issue_privacy import RESTRICTED_REPORT_LINE, withheld_from_sinks

logger = logging.getLogger(__name__)

_EXCERPT_CHARS = 300
_GOOGLE_CHAT_HOST = "chat.googleapis.com"


def _config_value() -> str:
    try:
        from app.instance_config import get_value

        return str(get_value("issues", "webhook_url", default="") or "")
    except Exception:  # noqa: BLE001 — config not loadable → no mirror, never a crash
        return ""


def issues_webhook_url() -> str:
    return (os.environ.get("AGNES_ISSUES_WEBHOOK_URL") or _config_value()).strip()


def _excerpt(body: str | None) -> str:
    flat = " ".join((body or "").split())
    return flat if len(flat) <= _EXCERPT_CHARS else flat[: _EXCERPT_CHARS - 1] + "…"


def _meta_parts(row: dict) -> list[str]:
    ctx = row.get("context_json") or {}
    meta = []
    if row.get("page_url"):
        meta.append(f"Page: {row['page_url']}")
    version = ctx.get("app_version")
    if version:
        commit = ctx.get("app_commit")
        meta.append(f"Version {version} ({commit})" if commit else f"Version {version}")
    if ctx.get("chat_session_id"):
        meta.append(f"chat session {ctx['chat_session_id']}")
    return meta


def build_text(row: dict, *, public_base_url: str) -> str:
    base = public_base_url.rstrip("/")
    who = row.get("created_by_email") or row.get("created_by") or "unknown"
    # No `kind` in the headline: no caller sends one any more, so the column's
    # `NOT NULL DEFAULT 'bug'` made the parenthetical read "(bug)" on every
    # message — a classification nobody chose, in the one place an operator
    # would read it as one. The tracker's own category, applied at triage, is
    # what classifies a report now; it does not exist yet when this fires.
    restricted = withheld_from_sinks(row)
    if restricted:
        lines = [f"New issue #{row['number']}", RESTRICTED_REPORT_LINE]
    else:
        lines = [f"New issue #{row['number']} from {who}", str(row.get("title", "")).strip()]
    excerpt = None if restricted else _excerpt(row.get("body"))
    if excerpt:
        lines.append(f"> {excerpt}")
    meta = [] if restricted else _meta_parts(row)
    if meta:
        lines.append("  ·  ".join(meta))
    if row.get("screenshot_path") and not restricted and base:
        lines.append(f"Screenshot: {base}/api/issues/{row['id']}/screenshot  (login required)")
    # Both routes on one line, so the message gains a link without gaining a
    # line: the operator reading this in Slack is one click from the queue,
    # the one reading it in a terminal still has the command (#2640).
    # `?report=` is local Agnes routing — the repository resolves the number
    # as readily as the `iss_` id — so the link is as good on an instance
    # with no support tracker configured.
    #
    # Marked `(admin)` for the same reason the screenshot line says `(login
    # required)`: this is a team channel, and neither route answers an
    # arbitrary reader. `/admin/issues` is `Depends(require_admin)` outright.
    # `agnes admin issue show` is not — it resolves the caller's OWN report,
    # or any report for an admin (`app/api/issues.py::_owned_or_admin`) — but
    # the person reading a mirrored report is almost never its reporter, so
    # without the `Admin` group the two ends are a 403 page and a 404. Saying
    # so before the click is cheaper than a wall after it.
    #
    # The web link is dropped when `/admin/issues` itself would 302 home
    # (TCRD-396: the issue_reports switch, off by default, gates the PAGE —
    # never the API this notifier fires from, so a report can still land
    # while the page that would show it redirects). Checked inline rather
    # than importing `app.web.router._issue_reporting_available` — a service
    # module reaching into the web layer for one predicate is the wrong
    # direction; keep this in step with that gate if it ever changes shape.
    # The CLI command needs neither switch nor Postgres UI — it stays either way.
    if base and _issue_reporting_page_available():
        lines.append(
            f"Show: {base}/admin/issues?report={row['number']}  ·  agnes admin issue show {row['number']}  (admin)"
        )
    else:
        lines.append(f"Show: agnes admin issue show {row['number']}  (admin)")
    return "\n".join(lines)


def _issue_reporting_page_available() -> bool:
    """Whether `/admin/issues` renders instead of redirecting home — same
    predicate as `app.web.router._issue_reporting_available`, duplicated
    rather than imported (see the call site's comment)."""
    try:
        from app.switches import switch_value
        from src.repositories import use_pg

        return bool(switch_value("issue_reports")) and bool(use_pg())
    except Exception:  # noqa: BLE001 — decoration only: worst case, an extra dead link
        return False


def _is_google_chat(url: str) -> bool:
    try:
        return urlsplit(url).hostname == _GOOGLE_CHAT_HOST
    except ValueError:
        return False


def _screenshot_url(row: dict, base: str) -> str:
    from app.services.issue_file_links import mint_screenshot

    link = mint_screenshot(str(row["id"]))
    return link.url if link else f"{base}/api/issues/{row['id']}/screenshot"


def _paragraph(text: str) -> dict:
    return {"textParagraph": {"text": html.escape(text, quote=False)}}


def _button(label: str, url: str) -> dict:
    return {"text": label, "onClick": {"openLink": {"url": url}}}


def build_google_chat_message(row: dict, *, public_base_url: str) -> dict:
    base = public_base_url.rstrip("/")
    who = row.get("created_by_email") or row.get("created_by") or "unknown"
    restricted = withheld_from_sinks(row)
    headline = f"New issue #{row['number']}" if restricted else f"New issue #{row['number']} from {who}"
    widgets: list[dict] = []
    excerpt = RESTRICTED_REPORT_LINE if restricted else _excerpt(row.get("body"))
    if excerpt:
        widgets.append(_paragraph(excerpt))
    meta = [] if restricted else _meta_parts(row)
    if meta:
        widgets.append(_paragraph("  ·  ".join(meta)))
    buttons = []
    if base and _issue_reporting_page_available():
        buttons.append(_button("Open in Agnes (admin)", f"{base}/admin/issues?report={row['number']}"))
    if row.get("screenshot_path") and not restricted and base:
        buttons.append(_button("Screenshot", _screenshot_url(row, base)))
    if buttons:
        widgets.append({"buttonList": {"buttons": buttons}})
    widgets.append(_paragraph(f"agnes admin issue show {row['number']}  (admin)"))
    title = "Restricted report" if restricted else " ".join(str(row.get("title", "")).split())
    subtitle = "" if restricted else f"from {who}"
    return {
        "text": headline,
        "cardsV2": [
            {
                "cardId": f"issue-{row['id']}",
                "card": {
                    "header": {"title": f"#{row['number']} {title}", "subtitle": subtitle},
                    "sections": [{"widgets": widgets}],
                },
            }
        ],
    }


def notify_issue_filed(row: dict, *, public_base_url: str) -> bool:
    """Post the summary; ``True`` only when the webhook answered 2xx."""
    url = issues_webhook_url()
    if not url:
        logger.debug("issues.webhook_url not configured; report %s kept in the instance only", row.get("id"))
        return False
    if _is_google_chat(url):
        payload = build_google_chat_message(row, public_base_url=public_base_url)
    else:
        payload = {"text": build_text(row, public_base_url=public_base_url)}
    return bool(post_webhook(url, payload))
