from __future__ import annotations

from typing import Any

from app.chat.approval_preview import bare_tool_name
from app.chat.artifact_state_notes import tool_result_object

ACTIVE = "active"
PENDING = "pending"
REMOVED = "removed"
DELETED = "deleted"
SUGGESTED = "suggested"
REPLACED = "replaced"
_TOLD_STATUSES = (ACTIVE, PENDING)
_CONTENT_MAX = 300

State = tuple[str, int, str, bool]


def chat_note_states(messages: list[Any]) -> dict[str, tuple[State, str | None]]:
    notes: dict[str, tuple[State, str | None]] = {}
    for message in messages:
        for part in getattr(message, "parts", None) or []:
            written = _written_note(part)
            if written is not None and written[0] not in notes:
                notes[written[0]] = written[1]
    return notes


def _written_note(part: Any) -> tuple[str, tuple[State, str | None]] | None:
    if not isinstance(part, dict) or part.get("type") != "tool" or part.get("is_error") is True:
        return None
    if bare_tool_name(part.get("tool")) != "remember":
        return None
    result = tool_result_object(part.get("result"))
    if not isinstance(result, dict) or result.get("ok") is not True:
        return None
    note_id, status = result.get("id"), result.get("status")
    if not isinstance(note_id, str) or not note_id or status not in _TOLD_STATUSES:
        return None
    args = part.get("args")
    content = args.get("content") if isinstance(args, dict) else None
    replaces = result.get("replaces")
    return note_id, (
        (str(status), 1, content if isinstance(content, str) else "", False),
        replaces if isinstance(replaces, str) else None,
    )


def current_states(chat_id: str, agent_id: str, written: dict[str, tuple[State, str | None]]) -> dict[str, State]:
    if not written:
        return {}
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import agents_repo, memory_notes_repo

    agent = agents_repo().get_by_id(agent_id, include_managed=True)
    if agent is None:
        return {}
    reader = (
        MemoryReader.notebook_of_user(str(agent["owner_user_id"]))
        if agent.get("is_default")
        else MemoryReader.notebook_of_agent(str(agent["id"]))
    )
    repo = memory_notes_repo()
    rows = {note_id: repo.get(note_id, reader=reader) for note_id in written}
    earlier = {
        str(row["replaces_id"]): repo.get(str(row["replaces_id"]), reader=reader)
        for row in rows.values()
        if row is not None and row.get("replaces_id") and str(row["replaces_id"]) not in rows
    }
    lookup = {**earlier, **rows}
    states: dict[str, State] = {}
    for note_id, (told, _replaces) in written.items():
        row = rows[note_id]
        if row is not None and row.get("source_session_id") != chat_id:
            continue
        if row is None:
            states[note_id] = (DELETED, told[1], told[2], False)
            continue
        status = row.get("status")
        if status == "archived" and _replaced_in_chat(note_id, written, rows):
            status = REPLACED
        elif status not in (ACTIVE, PENDING, SUGGESTED):
            status = REMOVED
        states[note_id] = (
            str(status),
            int(row.get("current_revision") or 1),
            str(row.get("content") or ""),
            (lookup.get(str(row.get("replaces_id"))) or {}).get("status") == ACTIVE,
        )
    return states


def _replaced_in_chat(
    note_id: str, written: dict[str, tuple[State, str | None]], rows: dict[str, dict[str, Any] | None]
) -> bool:
    archived_at = (rows.get(note_id) or {}).get("archived_at")
    return archived_at is not None and any(
        replaces == note_id and _retired_by(rows.get(other), told, archived_at)
        for other, (told, replaces) in written.items()
    )


def _retired_by(successor: dict[str, Any] | None, told: State, archived_at: Any) -> bool:
    if successor is None:
        return told[0] == ACTIVE
    return successor.get("activated_at") == archived_at


def unsaid(current: dict[str, State], told: dict[str, State]) -> list[tuple[str, State, State]]:
    changes: list[tuple[str, State, State]] = []
    for note_id, now in current.items():
        before = told.get(note_id)
        if before is None or now[0] == REPLACED:
            continue
        if now[0] == before[0] and (now[0] in (REMOVED, DELETED) or now[1] == before[1]):
            continue
        changes.append((note_id, before, now))
    return changes


def _next_step() -> str:
    from app.chat.user_memory import brain_decides_alone

    if brain_decides_alone():
        return (
            "went to the Brain: Agnes checks it within a few minutes and either adds it for everyone or turns it down, with nothing "
            "for the user to approve; do not say it is saved for them or waiting for a reviewer."
        )
    return "waits for a reviewer; do not say it is saved for them."


def _quoted(content: str) -> str:
    text = " ".join(content.split()).replace("[", "(").replace("]", ")").replace("“", '"').replace("”", '"')
    if len(text) > _CONTENT_MAX:
        text = text[: _CONTENT_MAX - 1] + "…"
    return f"“{text}”"


def _line(note_id: str, before: State, now: State) -> str:
    was, status = before[0], now[0]
    note = f"- Your note {_quoted(before[2])} (memory id={note_id})"
    gone = "It is not saved; do not say it is remembered."
    if status in (REMOVED, DELETED) and was == PENDING:
        return f"{note} was declined by the user. {gone}"
    if status == REMOVED and now[3]:
        return f"{note} was undone by the user. The earlier note it replaced applies again. {gone}"
    if status == REMOVED:
        return f"{note} was undone by the user. {gone}"
    if status == DELETED:
        return f"{note} was deleted by the user. {gone}"
    if status == SUGGESTED:
        return f"{note} was suggested for everyone by the user. It left their personal notes and {_next_step()}"
    reads = f" It now reads: {_quoted(now[2])}" if now[1] != before[1] else ""
    if status == PENDING:
        return f"{note} is a proposal again, waiting for the user's decision; do not say it is saved.{reads}"
    if was == PENDING:
        return f"{note} was saved by the user and applies from their next conversation.{reads}"
    if was in (REMOVED, DELETED, SUGGESTED):
        return f"{note} was restored by the user and is saved again.{reads}"
    return f"{note} was edited by the user.{reads}"


def note_for(changes: list[tuple[str, State, State]]) -> str:
    lines = [_line(note_id, before, now) for note_id, before, now in changes]
    return "[Agnes note, not written by the user. Since your last turn:\n" + ("\n".join(lines) + "]\n\n")


__all__ = ["chat_note_states", "current_states", "note_for", "unsaid"]
