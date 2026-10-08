from __future__ import annotations

from typing import Any
from urllib.parse import quote


def conversation_url(session_id: str | None) -> str | None:
    if not session_id:
        return None
    return f"/chat?session={quote(str(session_id), safe='')}"


def viewer_email(user: Any) -> str | None:
    if not isinstance(user, dict):
        return None
    email = user.get("email")
    return email if isinstance(email, str) and email else None


def _can_open(session_id: str, email: str) -> bool:
    from src.repositories import chat_session_participants_repo, chat_session_repo

    session = chat_session_repo().get_session(session_id)
    if session is None:
        return False
    if session.user_email == email:
        return True
    try:
        participants = chat_session_participants_repo().get_session_participants(session_id)
    except Exception:  # noqa: BLE001
        return False
    return any(p.user_email == email and p.left_at is None for p in participants)


class ConversationLinks:
    def __init__(self, email: str | None) -> None:
        self._email = email
        self._seen: dict[str, bool] = {}

    def url_for(self, session_id: str | None) -> str | None:
        if not session_id or self._email is None:
            return None
        key = str(session_id)
        if key not in self._seen:
            try:
                self._seen[key] = _can_open(key, self._email)
            except Exception:  # noqa: BLE001
                self._seen[key] = False
        return conversation_url(key) if self._seen[key] else None
