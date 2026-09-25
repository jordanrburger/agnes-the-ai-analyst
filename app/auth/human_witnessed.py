"""Refuse credentials that are not a human at a keyboard.

Some owner-facing writes widen what an agent can do with nobody watching:
its own credentials, its unattended tool approvals, its execution ceilings,
its inbound triggers. ``require_session_token`` keeps PATs out, but it
accepts a plain owner JWT that carries a ``chat_session_id`` claim — which is
exactly what the broker's ``_replay`` mints for a passthrough agent's
sandbox. Without this guard an agent could describe a request to the broker
and grant itself new authority.

``deny_non_human`` closes that for every such route: restricted principals
and view-as are refused by ``deny_principal``, and any request whose verified
token carries ``chat_session_id`` (``app/auth/dependencies.py`` sets
``request.state.chat_session_id``) is refused with
``403 not_available_to_agent_session``.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request

from app.chat.session_principal_guard import deny_principal


def deny_non_human(user: Any, request: Request, *, what: str = "This setting") -> None:
    """Raise 403 unless the caller is an interactive human session."""
    deny_principal(user)
    if getattr(request.state, "chat_session_id", None):
        raise HTTPException(
            status_code=403,
            detail={
                "code": "not_available_to_agent_session",
                "message": f"{what} is managed by the agent's owner, not from inside a session",
            },
        )
