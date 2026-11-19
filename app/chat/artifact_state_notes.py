from __future__ import annotations

import json
from typing import Any

from app.chat.approval_preview import bare_tool_name

TRASHED = "trashed"
AVAILABLE = "available"
_TITLE_MAX = 120
_WRITE_TOOLS = {"artifact_create": "id", "artifact_update": "artifact_id"}


def chat_artifact_ids(messages: list[Any], *, engine: bool) -> list[str]:
    ids: list[str] = []
    for message in messages:
        for part in getattr(message, "parts", None) or []:
            artifact_id = _written_artifact_id(part, engine=engine)
            if artifact_id and artifact_id not in ids:
                ids.append(artifact_id)
    return ids


def _written_artifact_id(part: Any, *, engine: bool) -> str | None:
    if not isinstance(part, dict) or part.get("type") != "tool" or part.get("is_error") is True:
        return None
    key = _WRITE_TOOLS.get(bare_tool_name(part.get("tool"), engine=engine) or "")
    if key is None:
        return None
    result = tool_result_object(part.get("result"))
    value = result.get(key) if isinstance(result, dict) else None
    return value if isinstance(value, str) and value else None


def tool_result_object(result: Any) -> Any:
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except ValueError:
            return None
    if isinstance(result, dict) and isinstance(result.get("content"), list):
        texts = [b.get("text") for b in result["content"] if isinstance(b, dict) and b.get("type") == "text"]
        return tool_result_object("".join(t for t in texts if isinstance(t, str))) if texts else None
    return result


def current_states(artifact_ids: list[str]) -> list[tuple[str, str, str]]:
    from src.repositories import artifacts_repo

    repo = artifacts_repo()
    states: list[tuple[str, str, str]] = []
    for artifact_id in dict.fromkeys(artifact_ids):
        row = repo.get(artifact_id)
        if row is None:
            continue
        state = TRASHED if row.get("status") == TRASHED else AVAILABLE
        states.append((artifact_id, _plain_title(row.get("title")), state))
    return states


def unsaid(states: list[tuple[str, str, str]], told: dict[str, str]) -> list[tuple[str, str, str]]:
    return [(i, title, state) for i, title, state in states if told.get(i, AVAILABLE) != state]


def state_changes(artifact_ids: list[str], told: dict[str, str]) -> list[tuple[str, str, str]]:
    return unsaid(current_states(artifact_ids), told)


def _plain_title(title: Any) -> str:
    text = " ".join(str(title or "").split()).replace("[", "(").replace("]", ")").replace("“", '"').replace("”", '"')
    if len(text) > _TITLE_MAX:
        text = text[: _TITLE_MAX - 1] + "…"
    return text or "Untitled artifact"


def note_for(changes: list[tuple[str, str, str]]) -> str:
    lines = []
    for artifact_id, title, state in changes:
        if state == TRASHED:
            lines.append(
                f"- “{title}” (artifact_id={artifact_id}) was moved to the trash. Do not edit, link or present it "
                "as available unless the user asks you to restore it."
            )
        else:
            lines.append(f"- “{title}” (artifact_id={artifact_id}) was restored from the trash and is available again.")
    return "[Agnes note, not written by the user. Since your last turn:\n" + "\n".join(lines) + "]\n\n"


__all__ = [
    "AVAILABLE",
    "TRASHED",
    "chat_artifact_ids",
    "current_states",
    "note_for",
    "state_changes",
    "tool_result_object",
    "unsaid",
]
