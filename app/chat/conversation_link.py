from __future__ import annotations

from collections.abc import Iterable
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


class ConversationLinks:
    def __init__(self, openable: Iterable[str] = ()) -> None:
        self._openable = frozenset(openable)

    @classmethod
    def resolve(cls, email: str | None, session_ids: Iterable[str | None]) -> ConversationLinks:
        ids = sorted({str(sid) for sid in session_ids if sid})
        if email is None or not ids:
            return cls()
        from src.repositories import chat_session_repo

        try:
            return cls(chat_session_repo().openable_session_ids(ids, email))
        except Exception:  # noqa: BLE001
            return cls()

    def url_for(self, session_id: str | None) -> str | None:
        if not session_id or str(session_id) not in self._openable:
            return None
        return conversation_url(str(session_id))
