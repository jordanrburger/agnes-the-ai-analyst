from __future__ import annotations

from urllib.parse import quote


def conversation_url(session_id: str | None) -> str | None:
    if not session_id:
        return None
    return f"/chat?session={quote(str(session_id), safe='')}"
