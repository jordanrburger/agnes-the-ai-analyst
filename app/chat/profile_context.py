"""Per-session context for a chat profile.

Profiles (``app.chat.profiles``) are static personas. Some sessions need the
persona to know what THIS session is about — the agent builder has to know
which agent it is editing and what its unsaved draft holds. The page sends
that as ``profile_context`` on ``POST /api/chat/sessions``; this module says
which profiles accept one and renders it into the Markdown the manager
appends to the profile's ``CLAUDE.md`` at spawn.

Rendering happens in the API layer, under the caller's identity, so the
renderer can enforce ownership (the agent builder 404s a non-owner exactly
as its turn endpoint does). The manager only ever sees text.

The registry is a function, not a table, on purpose: the renderer for a
profile lives beside that profile's other server code and is imported
lazily, so this module never drags an API router into the chat package.
"""

from __future__ import annotations

from typing import Any

from app.chat.profiles import AGENT_BUILDER_SLUG


def profile_takes_context(profile: str) -> bool:
    return profile == AGENT_BUILDER_SLUG


def profile_subject_id(profile: str, context: dict[str, Any] | None) -> str | None:
    """What this profiled session is authoring, as an id — or None.

    Stored on the session row (0137) so the conversation belongs to the thing
    it builds: the rail leaves it out and the builder finds it again when the
    owner reopens that draft. Kept beside the renderer because the answer is
    per-profile, and a profile that takes no context has no subject.
    """
    if not context:
        return None
    if profile == AGENT_BUILDER_SLUG:
        agent_id = context.get("agent_id")
        return str(agent_id) if agent_id else None
    return None


def render_profile_context(profile: str, context: dict[str, Any], user: dict[str, Any]) -> str:
    """Raises pydantic's ``ValidationError`` (a ``ValueError``) on a malformed
    context, ``ValueError`` for a profile that takes none, and the
    ``HTTPException`` of the profile's own access check."""
    if profile == AGENT_BUILDER_SLUG:
        from app.api.agent_builder import engine_context

        return engine_context(context, user)
    raise ValueError(f"profile {profile!r} takes no context")
