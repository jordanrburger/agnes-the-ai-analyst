from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

SWITCH = "settings_card_outcomes"
WINDOW = timedelta(hours=48)
MAX_TOLD = 5
DECIDED = {
    "applied": "applied: the person applied it; a later edit may have changed that setting again",
    "declined": "declined: the person declined it, nothing changed",
    "expired": "expired: nobody decided within 24 hours, nothing changed",
    "undone": "undone: it was applied and then taken back, nothing of it is in effect",
    "failed": "failed: it could not be applied, nothing changed",
}
HEAD = (
    "[What happened to settings cards proposed in this chat. This replaces anything said about them before: "
    "never call these changes pending and never ask the person to decline them. These are decisions, not the "
    "current setup: read it with agent_settings_get before saying what is in effect now.]"
)


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def _labels(row: dict[str, Any]) -> str:
    from app.api.agent_settings_changes import LABELS

    values = row["patch"].get("values", {})
    return ", ".join(LABELS[key] for key in LABELS if key in values) or "settings"


def _line(row: dict[str, Any], names: dict[str, str]) -> str:
    agent = names.get(str(row["agent_id"]), "an agent")
    return f"- Change {row['id']} ({_labels(row)}) for {agent}: {DECIDED[row['status']]}."


def _agent_names(rows: list[dict[str, Any]]) -> dict[str, str]:
    from src.repositories import agents_repo

    names: dict[str, str] = {}
    for agent_id in {str(row["agent_id"]) for row in rows}:
        agent = agents_repo().get_by_id(agent_id) or {}
        names[agent_id] = str(agent.get("name") or "an agent")
    return names


def _decided_at(row: dict[str, Any]) -> datetime:
    when = row.get("expires_at") if row["status"] == "expired" else row.get("decided_at")
    return when or row["created_at"]


def unsaid(session_id: str, told: dict[str, str]) -> list[dict[str, Any]]:
    from src.repositories import agent_settings_changes_repo

    since = datetime.now(UTC) - WINDOW
    rows = agent_settings_changes_repo().proposals_in_session(session_id, since)
    fresh = [row for row in rows if row["status"] in DECIDED and told.get(str(row["id"])) != row["status"]]
    return sorted(fresh, key=_decided_at)[-MAX_TOLD:]


def outcomes_note(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return ""
    names = _agent_names(rows)
    return "\n".join([HEAD, *(_line(row, names) for row in rows)]) + "\n"


def outcomes_turn(session_id: str, told: dict[str, str]) -> tuple[dict[str, str], str]:
    from src.repositories import RequiresPostgresBackend

    if not enabled():
        return {}, ""
    try:
        rows = unsaid(session_id, told)
    except RequiresPostgresBackend:
        return {}, ""
    return {str(row["id"]): str(row["status"]) for row in rows}, outcomes_note(rows)
