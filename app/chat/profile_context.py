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

from app.chat.profiles import AGENT_BUILDER_SLUG, ARTIFACT_DISCUSS_SLUG


def profile_takes_context(profile: str) -> bool:
    return profile in (AGENT_BUILDER_SLUG, ARTIFACT_DISCUSS_SLUG)


def profile_subject_is_exclusive(profile: str) -> bool:
    """Whether ``profile_subject_id`` names a subject only ONE conversation
    may ever be current about — the agent builder's draft, which has one
    owner and one live editing session by construction. ``release_profile_
    subject`` (``ChatManager.create_session``) archives every session
    carrying the subject with no user/profile filter, so it must run only
    for a profile answering True here: an artifact is read by many users at
    once, and archiving user A's ``artifact-discuss`` conversation about it
    because user B opened one of their own would silently destroy someone
    else's transcript."""
    return profile == AGENT_BUILDER_SLUG


def profile_context_from_subject(profile: str, subject: str) -> dict[str, Any]:
    """The ``profile_context`` shape a respawn rebuilds from — the inverse of
    :func:`profile_subject_id`, since a respawn has only the row's
    ``profile_subject_id`` column to start from, not the original context
    dict the session was created with."""
    if profile == AGENT_BUILDER_SLUG:
        return {"agent_id": subject}
    if profile == ARTIFACT_DISCUSS_SLUG:
        return {"artifact_id": subject}
    return {}


def profile_subject_id(profile: str, context: dict[str, Any] | None) -> str | None:
    """What this profiled session is authoring, as an id — or None.

    Stored on the session row (0145) so the conversation belongs to the thing
    it builds: the rail leaves it out and the builder finds it again when the
    owner reopens that draft. Kept beside the renderer because the answer is
    per-profile, and a profile that takes no context has no subject.
    """
    if not context:
        return None
    if profile == AGENT_BUILDER_SLUG:
        agent_id = context.get("agent_id")
        return str(agent_id) if agent_id else None
    if profile == ARTIFACT_DISCUSS_SLUG:
        artifact_id = context.get("artifact_id")
        return str(artifact_id) if artifact_id else None
    return None


def render_profile_context(profile: str, context: dict[str, Any], user: dict[str, Any]) -> str:
    """Raises pydantic's ``ValidationError`` (a ``ValueError``) on a malformed
    context, ``ValueError`` for a profile that takes none, and the
    ``HTTPException`` of the profile's own access check."""
    if profile == AGENT_BUILDER_SLUG:
        from app.api.agent_builder import engine_context

        return engine_context(context, user)
    if profile == ARTIFACT_DISCUSS_SLUG:
        return _artifact_discuss_context(context, user)
    raise ValueError(f"profile {profile!r} takes no context")


class _ArtifactDiscussContext:
    """Validates ``{"artifact_id": str}`` the same way pydantic validates the
    agent builder's ``EngineContext`` — a non-str, missing, or over-long id
    raises ``ValidationError`` (a ``ValueError``)."""

    def __init__(self, **raw: Any) -> None:
        from pydantic import BaseModel, Field

        class _Model(BaseModel):
            artifact_id: str = Field(min_length=1, max_length=64)

        self.artifact_id = _Model(**raw).artifact_id


def _artifact_discuss_context(context: dict[str, Any], user: dict[str, Any]) -> str:
    """The Markdown appended to the ``artifact-discuss`` profile's CLAUDE.md.

    ``artifact_id`` is the identifier the session was opened with — the
    internal id or the share id (the reader menu's "Discuss in Agnes" link
    sends the share id). Resolved exactly as the agent read routes resolve
    it (``app/artifacts/access.py::resolve_agent_artifact`` +
    ``agent_read_level``: a grant, or — by the CURRENT share id only — a
    public link a signed-in person may open on the reader host), so a
    respawn after "Rotate link" fails closed. 404 (never 403) when the
    caller cannot see it at all, the existence non-leak rule every artifact
    surface uses. The rendered text names that same identifier, which is
    what the agent's own ``artifact_read`` calls must pass along.
    The rendered text carries ONLY the artifact id and its head version
    number: never the title, summary, or any author-written content, which
    is untrusted input and must not reach the system prompt.
    """
    from fastapi import HTTPException

    from app.artifacts.access import agent_read_level, at_least, resolve_agent_artifact
    from app.chat.session_principal_guard import deny_principal

    # Same refusal the session route already gives a restricted principal
    # before it ever renders a context — repeated here so the renderer is
    # safe for any other caller too (see the agent builder's own
    # `engine_context`, which does the same).
    deny_principal(user)

    ctx = _ArtifactDiscussContext(**context)
    pub = resolve_agent_artifact(ctx.artifact_id)
    level = agent_read_level(user, pub, ctx.artifact_id) if pub else None
    if pub is None or level is None or not at_least(level, "read"):
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
    return (
        f"This conversation is about the artifact with id {ctx.artifact_id} "
        f"(head version {pub.get('head_version')}). Start by reading it with "
        "artifact_read."
    )
