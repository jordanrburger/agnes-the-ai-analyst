from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

WINDOW = timedelta(hours=48)
MAX_TOLD = 5
DECIDED = {
    "executed": "",
    "declined": "declined: the person chose Don't run, nothing changed",
    "expired": "expired: nobody decided in time, nothing changed",
    "failed": "did not complete: it may or may not have run, check before trying again",
}
HEAD = (
    "[What happened to admin changes that waited for the person on a card in this chat. This replaces anything "
    "said about them before: never call these changes pending, and do not send a declined or expired change "
    "again unless the person asks for it.]"
)

RESUME_PROMPT = (
    "[Agnes: The person decided on the admin change card you stopped for; the note above says what happened. "
    "Carry on from where you stopped.]"
)


def _decided_at(row: dict[str, Any], state: str) -> datetime:
    if state == "expired":
        return row.get("expires_at") or row["created_at"]
    return row.get("finished_at") or row.get("decided_at") or row["created_at"]


def _summary(row: dict[str, Any]) -> str:
    preview = row.get("preview")
    summary = str(preview.get("summary") or "").strip() if isinstance(preview, dict) else ""
    return summary or f"{row.get('method')} {row.get('path') or row.get('route_template')}"


def _executed(status: Any) -> str:
    if not isinstance(status, int):
        return "the person chose Run it and it was sent, but its outcome is not known; check before trying again"
    if status >= 500:
        return f"the person chose Run it, but it failed on the server (HTTP {status}); check before trying again"
    if status >= 400:
        return f"the person chose Run it, but the server refused it (HTTP {status}), so nothing changed"
    if status == 202:
        return "the person chose Run it and the server accepted it (HTTP 202); it may still be running"
    return f"ran: the person chose Run it and the change was made (HTTP {status})"


SUPERSEDED_LINE = (
    "not run: the person sent a new message instead of answering the card, nothing changed; if it is still "
    "needed, ask for it again at the end of your answer"
)


def _line(row: dict[str, Any], state: str) -> str:
    if state == "executed":
        result = _executed(row.get("result_status"))
    elif state == "expired" and row.get("state_reason") == "superseded":
        result = SUPERSEDED_LINE
    else:
        result = DECIDED[state]
    return f"- Admin change {row['id']} ({_summary(row)}): {result}."


def unsaid(session_id: str, user_id: str, told: dict[str, str]) -> list[tuple[dict[str, Any], str]]:
    from app.chat.admin_changes import effective_state
    from src.repositories import chat_admin_changes_repo

    now = datetime.now(UTC)
    fresh: list[tuple[datetime, dict[str, Any], str]] = []
    for row in chat_admin_changes_repo().list_for_session(session_id, user_id):
        if row.get("policy") != "ask":
            continue
        state = effective_state(row, now)
        if state not in DECIDED or told.get(str(row["id"])) == state:
            continue
        when = _decided_at(row, state)
        if when < now - WINDOW:
            continue
        fresh.append((when, row, state))
    fresh.sort(key=lambda item: item[0])
    return [(row, state) for _, row, state in fresh[-MAX_TOLD:]]


def outcomes_turn(session_id: str, user_id: str | None, told: dict[str, str]) -> tuple[dict[str, str], str]:
    from src.repositories import RequiresPostgresBackend

    if not user_id:
        return {}, ""
    try:
        rows = unsaid(session_id, user_id, told)
    except RequiresPostgresBackend:
        return {}, ""
    if not rows:
        return {}, ""
    return {str(row["id"]): state for row, state in rows}, "\n".join(
        [HEAD, *(_line(row, state) for row, state in rows)]
    ) + "\n"
