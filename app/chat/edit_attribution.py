from __future__ import annotations

from typing import Any


def edit_attribution(request: Any, user: Any) -> tuple[str | None, str | None]:
    from app.auth.session_binding import request_chat_session_id
    from app.chat.session_status import read_executing_turn

    session_id = request_chat_session_id(request, user)
    if not session_id:
        return None, None
    return session_id, read_executing_turn(session_id)
