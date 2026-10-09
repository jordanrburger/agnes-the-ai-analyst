"""Inbox: rewrite rows written as one sentence into the name-plus-event shape.

Revision ID: 0248_rewrite_inbox_row_wording
Revises: 0247_notification_inbox_seen
Create Date: 2026-10-08
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date, datetime

import sqlalchemy as sa
from alembic import op

revision: str = "0248_rewrite_inbox_row_wording"
down_revision: str | Sequence[str] | None = "0247_notification_inbox_seen"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SEPARATOR = " · "
_OPEN, _CLOSE = "“", "”"
_DECLINED_TITLE = "Your access request was declined"
_BATCH = 500
_KINDS = [
    "artifact_share",
    "artifact_mention",
    "artifact_access_request",
    "artifact_code_review",
    "agent_schedule_attention",
    "artifact_watch",
    "artifact_expiry",
    "store_verification",
    "store_submission",
    "agent_share_decision",
    "agent_share_changed",
    "issue_support_reply",
]


def _q() -> str:
    return f"{_OPEN}(.+){_CLOSE}"


_SHARE = re.compile(rf"^(.+) shared {_q()} with you as (\w+)$")
_MENTION = re.compile(rf"^(.+) mentioned you in {_q()}$")
_ACCESS_REQUEST = re.compile(rf"^(.+) requests access to {_q()}$")
_CODE_REVIEW = re.compile(rf"^Live data held on {_q()} version (\d+)$")
_ATTENTION = re.compile(r"^(.+) (failed|is asking you something|had a tool call refused)$")
_WATCH = re.compile(rf"^Watch {_q()}: your agent (answered|could not finish)$")
_EXPIRY = re.compile(rf"^{_q()} (expires|expired) on (\d{{4}}-\d{{2}}-\d{{2}})(?: .*)?$")
_SHARE_DECLINED = re.compile(rf"^Sharing {_q()} with (.+) was declined$")
_CAN_USE = re.compile(rf"^(.+) can now use {_q()}$")
_CAN_NO_LONGER_USE = re.compile(rf"^(.+) can no longer use {_q()}$")
_CHANGED_BY = re.compile(r"^Changed by (.+?)(?: on the Access page| from Share| when the group was deleted)?\.$")
_SUPPORT = re.compile(rf"^Support (replied|is waiting for your reply) on (\S+)(?: {_q()})?$")

_VERIFICATION = (
    (re.compile(rf"^{_q()} was verified$"), "Verified"),
    (re.compile(rf"^Changes were requested on {_q()}$"), "Changes requested"),
    (re.compile(rf"^Verification was removed from {_q()}$"), "Verification removed"),
)
_SUBMISSION = (
    (re.compile(rf"^{_q()} passed review$"), "Approved"),
    (re.compile(rf"^An admin approved {_q()}$"), "Approved by an admin"),
    (re.compile(rf"^{_q()} was blocked by the automatic review$"), "Blocked by AI review"),
    (re.compile(rf"^An admin removed {_q()}$"), "Removed by an admin"),
    (re.compile(rf"^Your submission {_q()} was reviewed$"), "Reviewed"),
)
_ATTENTION_BODIES = {
    "failed": "Run failed",
    "is asking you something": "Asking you a question",
    "had a tool call refused": "Tool call refused",
}


def _name(raw: str) -> str:
    text = " ".join(raw.split())
    if "@" not in text:
        return text
    local = text.split("@", 1)[0]
    words = [w for w in re.split(r"[._\-+\s]+", local) if w]
    return " ".join(w[:1].upper() + w[1:] for w in words) or text


def _body(event: str, *details: str) -> str:
    return _SEPARATOR.join([event, *[d for d in details if d]])


def _short_date(value: date) -> str:
    return f"{value.strftime('%b')} {value.day}"


def _expiry_event(phase: str, deadline: date, created_on: date | None) -> str:
    if phase == "expired":
        return "Expired"
    if created_on is None:
        return "Expires"
    days = (deadline - created_on).days
    return "Expires today" if days <= 0 else "Expires tomorrow" if days == 1 else f"Expires in {days} days"


def rewrite_row(kind: str, title: str, body: str | None, created_on: date | None = None) -> tuple[str, str] | None:
    if kind == "artifact_share" and (m := _SHARE.match(title)):
        return m.group(2), _body("Shared with you", _name(m.group(1)), m.group(3).capitalize())
    if kind == "artifact_mention" and (m := _MENTION.match(title)):
        return m.group(2), _body("Mentioned you", _name(m.group(1)))
    if kind == "artifact_access_request" and (m := _ACCESS_REQUEST.match(title)):
        return m.group(2), _body("Wants access", _name(m.group(1)))
    if kind == "artifact_code_review" and (m := _CODE_REVIEW.match(title)):
        return m.group(1), _body("Live data on hold", "security check", f"Version {m.group(2)}")
    if kind == "agent_schedule_attention" and not body and (m := _ATTENTION.match(title)):
        return m.group(1), _ATTENTION_BODIES[m.group(2)]
    if kind == "artifact_watch" and (m := _WATCH.match(title)):
        return m.group(1), "Watch agent answered" if m.group(2) == "answered" else "Watch agent couldn't finish"
    if kind == "artifact_expiry" and (m := _EXPIRY.match(title)):
        deadline = date.fromisoformat(m.group(3))
        return m.group(1), _body(_expiry_event(m.group(2), deadline, created_on), _short_date(deadline))
    if kind == "store_verification":
        for pattern, event in _VERIFICATION:
            if m := pattern.match(title):
                return m.group(1), event
    if kind == "store_submission":
        for pattern, event in _SUBMISSION:
            if m := pattern.match(title):
                return m.group(1), event
    if kind == "agent_share_decision":
        if m := _CAN_USE.match(title):
            return m.group(2), f"Shared with {m.group(1)}"
        if m := _SHARE_DECLINED.match(title):
            return m.group(1), f"Share with {m.group(2)} declined"
    if kind == "agent_share_changed" and (changed_by := _CHANGED_BY.match(body or "")):
        actor = _name(changed_by.group(1))
        if m := _CAN_USE.match(title):
            return m.group(2), _body(f"Shared with {m.group(1)}", actor)
        if m := _CAN_NO_LONGER_USE.match(title):
            return m.group(2), _body(f"Removed from {m.group(1)}", actor)
    if kind == "issue_support_reply" and (m := _SUPPORT.match(title)):
        event = "Support replied" if m.group(1) == "replied" else "Support is waiting for you"
        return m.group(3) or "Issue", _body(event, m.group(2))
    return None


def _declined_rewrites(conn) -> list[dict[str, str]]:
    rows = (
        conn.execute(
            sa.text(
                "SELECT n.id, a.title AS artifact_title, d.name AS decider_name, d.email AS decider_email "
                "FROM notifications n "
                "JOIN artifact_access_requests r ON r.id = n.target_id "
                "JOIN artifacts a ON a.id = r.artifact_id "
                "LEFT JOIN users d ON d.id = r.decided_by "
                "WHERE n.kind = 'artifact_access_request_declined' AND n.title = :t"
            ),
            {"t": _DECLINED_TITLE},
        )
        .mappings()
        .all()
    )
    result = []
    for row in rows:
        title = " ".join(str(row["artifact_title"] or "").split()) or "Untitled"
        decider = _name(str(row["decider_name"] or row["decider_email"] or ""))
        result.append({"id": str(row["id"]), "title": title, "body": _body("Access declined", decider)})
    return result


def upgrade() -> None:
    conn = op.get_bind()
    rows = (
        conn.execute(
            sa.text("SELECT id, kind, title, body, created_at FROM notifications WHERE kind = ANY(:kinds)"),
            {"kinds": _KINDS},
        )
        .mappings()
        .all()
    )
    updates: list[dict[str, str]] = []
    for row in rows:
        created = row["created_at"]
        created_on = created.date() if isinstance(created, datetime) else None
        rewritten = rewrite_row(row["kind"], row["title"], row["body"], created_on)
        if rewritten is not None:
            updates.append({"id": row["id"], "title": rewritten[0], "body": rewritten[1]})
    updates.extend(_declined_rewrites(conn))
    statement = sa.text("UPDATE notifications SET title = :title, body = :body WHERE id = :id")
    for start in range(0, len(updates), _BATCH):
        conn.execute(statement, updates[start : start + _BATCH])


def downgrade() -> None:
    pass
