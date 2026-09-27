"""Who may do what to an artifact — spec §7 in one place.

Roles (product names, Google-Docs style, 2026-09-23) over the STORED level
values, which never changed:

========== ============== ================================================
role       stored level   may
========== ============== ================================================
Reader     ``read``       read
Commenter  ``contribute`` read + comment
Editor     ``manage``     publish versions, change settings, moderate
                          comments (mark addressed / dismiss / reopen)
========== ============== ================================================

The owner and Admins are full Editors. Wherever a level is GIVEN (REST,
CLI, MCP) the role names are accepted too, case-insensitively —
:func:`normalize_level` is the one parser.
"""

from __future__ import annotations

from typing import Any

from fastapi import Depends, HTTPException, Request

from app.auth.dependencies import get_current_user
from app.auth.session_principal import PRINCIPAL_TYPES

LEVEL_ORDER: tuple[str, ...] = ("read", "contribute", "manage", "owner", "admin")

#: The product name of each stored level — what every UI, doc and CLI line
#: says. The stored values are the dict keys.
ROLE_NAMES: dict[str, str] = {
    "read": "Reader",
    "contribute": "Commenter",
    "manage": "Editor",
    "owner": "Owner",
    "admin": "Admin",
}

#: The grantable levels, and the role names accepted for them.
GRANTABLE_LEVELS: tuple[str, ...] = ("read", "contribute", "manage")
LEVEL_ALIASES: dict[str, str] = {"reader": "read", "commenter": "contribute", "editor": "manage"}


def normalize_level(value: object) -> str | None:
    """A grantable stored level from a stored value or a role name
    (``Reader``/``Commenter``/``Editor``, any case), else ``None``."""
    if not isinstance(value, str):
        return None
    key = value.strip().lower()
    key = LEVEL_ALIASES.get(key, key)
    return key if key in GRANTABLE_LEVELS else None


def role_name(level: str | None) -> str | None:
    return ROLE_NAMES.get(level or "")


def _rank(level: str | None) -> int:
    return LEVEL_ORDER.index(level) if level in LEVEL_ORDER else -1


def at_least(level: str | None, required: str) -> bool:
    return _rank(level) >= _rank(required)


def human_id(user: Any) -> str:
    from app.auth.session_principal import AgentPrincipal, DataAppViewerPrincipal, SessionPrincipal

    if isinstance(user, AgentPrincipal):
        return str(user.caller_user_id or user.owner_user_id)
    if isinstance(user, DataAppViewerPrincipal):
        return str(user.viewer_user_id)
    if isinstance(user, SessionPrincipal):
        return str(user.participant_user_ids[0])
    return str(user["id"])


def require_person(user: Any) -> str:
    """The signed-in person's id, or ``403 principal_not_supported`` for a
    restricted principal (agent / co-session / data-app viewer credential).

    For the surfaces that act as, or on the private state of, the PERSON —
    their design systems, their private tags, publishing on behalf of a
    co-session — which a principal's intersection cannot express."""
    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(
            status_code=403,
            detail={
                "error": "principal_not_supported",
                "message": "this action needs a person's own credential, not an agent or shared-session one",
            },
        )
    return human_id(user)


def _is_admin(user: Any) -> bool:
    return (not isinstance(user, PRINCIPAL_TYPES)) and bool(user.get("is_admin"))


def _group_ids(user_id: str) -> list[str]:
    from app.auth.access import _user_group_ids

    return sorted(_user_group_ids(user_id))


def _read_grant_matches(artifact_id: str, group_ids: list[str]) -> bool:
    from src.repositories import resource_grants_repo

    return resource_grants_repo().has_grant(group_ids, "artifact", artifact_id, include_everyone=True)


def _level_for_groups(artifact_id: str, group_ids: list[str]) -> str | None:
    from src.repositories import artifacts_repo

    return artifacts_repo().level_for_groups(artifact_id, group_ids)


def _level_for_user(artifact_id: str, user_id: str) -> str | None:
    from src.repositories import artifacts_repo

    return artifacts_repo().user_level(artifact_id, user_id)


def restricted_principal_scope(user: Any) -> tuple[list[str], str | None] | None:
    """For a restricted principal, ``(artifact ids in its intersection,
    its agent id or None)``; ``None`` for a person.

    The list query (``ArtifactsPgRepository.list_view``) narrows by exactly
    this, so the list and :func:`effective_level` answer the same rule."""
    if not isinstance(user, PRINCIPAL_TYPES):
        return None
    from app.auth.session_principal import AgentPrincipal

    intersection: dict[str, frozenset[str]] = getattr(user, "intersection", {})
    ids = sorted(intersection.get("artifact", frozenset()))
    return ids, (str(user.agent_id) if isinstance(user, AgentPrincipal) else None)


def _principal_level(principal: Any, artifact: dict) -> str | None:
    """A restricted principal's level: never the person it acts for.

    Same authority as ``require_resource_access`` gives it on every other
    resource family — membership in its live ``intersection`` (``read``;
    a grant row carries no Commenter/Editor level into it) — plus one thing
    only an agent has: it OWNS what it published itself for this person
    (``created_by_agent_id``), which is how an agent updates its own
    artifact. No ownership, group levels, instance-wide visibility or Admin
    of the human behind it (review #4)."""
    from app.auth.session_principal import AgentPrincipal

    if (
        isinstance(principal, AgentPrincipal)
        and artifact.get("created_by_agent_id")
        and str(artifact["created_by_agent_id"]) == str(principal.agent_id)
        and artifact["owner_user_id"] == human_id(principal)
    ):
        return "owner"
    if artifact["id"] in principal.intersection.get("artifact", frozenset()):
        return "read"
    return None


def effective_level(user: Any, artifact: dict) -> str | None:
    """The caller's level on ``artifact``, or ``None`` when they cannot see it.

    A TRASHED artifact is visible to its owner and Admins only (PR #2969
    decision 4): every other level — a grant, a role, instance-wide
    visibility — answers ``None``, so each route that resolves an artifact
    through here (and ``require_artifact_level``) 404s it uniformly, and
    ``ArtifactsPgRepository.list_view`` applies the same rule to lists.
    """
    level = _live_level(user, artifact)
    if artifact.get("status") == "trashed" and level not in ("owner", "admin"):
        return None
    return level


def _live_level(user: Any, artifact: dict) -> str | None:
    if isinstance(user, PRINCIPAL_TYPES):
        return _principal_level(user, artifact)
    if _is_admin(user):
        return "admin"
    uid = human_id(user)
    if artifact["owner_user_id"] == uid:
        return "owner"
    groups = _group_ids(uid)
    granted = _level_for_groups(artifact["id"], groups)
    if not granted and _read_grant_matches(artifact["id"], groups):
        granted = "read"
    if not granted and artifact["visibility"] == "instance" and artifact["instance_audience"] == "everyone":
        granted = "read"
    if granted == "manage":
        # A direct grant is capped at GRANTABLE_LEVELS (read/contribute/
        # manage), the same ceiling as a group grant — it can never beat an
        # already-"manage" result, so skip the query.
        return granted
    user_granted = _level_for_user(artifact["id"], uid)
    if _rank(user_granted) > _rank(granted):
        return user_granted
    return granted


def may_comment(level: str | None, artifact: dict) -> bool:
    """Commenters and Editors always; everyone else who can open the artifact
    only while "Anyone who can open it may comment" (``comments_open``) is on.
    ``level`` is ``None`` for a caller with no identity, who never may."""
    if level is None:
        return False
    if at_least(level, "contribute"):
        return True
    return bool(artifact.get("comments_open", True))


def may_see_all_comments(level: str | None, artifact: dict) -> bool:
    """Editors always; everyone else only while "Comments are visible to
    everyone who can open it" (``comments_visible``) is on — otherwise they
    see only the threads they started."""
    return at_least(level, "manage") or bool(artifact.get("comments_visible", True))


def audience_ok(artifact: dict, group_ids: list[str] | None = None, user_ids: list[str] | None = None) -> bool:
    """Whether the artifact's backing account may still serve this sharing.

    Thin alias of :func:`src.artifacts.audience.audience_covers`, the one
    definition of the rule: the artifact's EFFECTIVE audience — its grant
    groups (``group_ids``, or the current grants when omitted) plus its
    directly-granted people (``user_ids``, or the current direct grants when
    omitted) plus the ``Everyone`` group when ``instance``/``everyone`` or
    ``public`` visibility opens it to every account — must fit inside the
    ``shared`` backing account's ``artifact_audience``. ``viewer`` and
    ``none`` modes have no account to answer for and always pass.
    """
    from src.artifacts.audience import audience_covers

    return audience_covers(artifact, group_ids, grant_user_ids=user_ids)


def require_artifact_level(required: str):
    """Dependency factory: ``(user, artifact, level)`` or 404/403.

    404 (never 403) when the caller cannot see the artifact at all — the
    same existence non-leak rule as ``app/api/sharing.py``."""

    def _dep(request: Request, user: Any = Depends(get_current_user)):
        from src.repositories import artifacts_repo

        pub = artifacts_repo().get(request.path_params["artifact_id"])
        level = effective_level(user, pub) if pub else None
        if pub is None or level is None:
            raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
        if not at_least(level, required):
            raise HTTPException(status_code=403, detail={"error": "insufficient_level", "required": required})
        return user, pub, level

    _dep.__qualname__ = f"require_artifact_level.<locals>._dep[{required}]"
    return _dep
