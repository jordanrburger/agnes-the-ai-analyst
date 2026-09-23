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


def _is_admin(user: Any) -> bool:
    return (not isinstance(user, PRINCIPAL_TYPES)) and bool(user.get("is_admin"))


def _group_ids(user_id: str) -> list[str]:
    from app.auth.access import _user_group_ids

    return sorted(_user_group_ids(user_id))


def _read_grant_matches(publication_id: str, group_ids: list[str]) -> bool:
    from src.repositories import resource_grants_repo

    return resource_grants_repo().has_grant(group_ids, "publication", publication_id, include_everyone=True)


def _level_for_groups(publication_id: str, group_ids: list[str]) -> str | None:
    from src.repositories import publications_repo

    return publications_repo().level_for_groups(publication_id, group_ids)


def effective_level(user: Any, publication: dict) -> str | None:
    if _is_admin(user):
        return "admin"
    uid = human_id(user)
    if publication["owner_user_id"] == uid:
        return "owner"
    groups = _group_ids(uid)
    granted = _level_for_groups(publication["id"], groups)
    if granted:
        return granted
    if _read_grant_matches(publication["id"], groups):
        return "read"
    if publication["visibility"] == "instance" and publication["instance_audience"] == "everyone":
        return "read"
    return None


def may_comment(level: str | None, publication: dict) -> bool:
    """Commenters and Editors always; everyone else who can open the artifact
    only while "Anyone who can open it may comment" (``comments_open``) is on.
    ``level`` is ``None`` for a caller with no identity, who never may."""
    if level is None:
        return False
    if at_least(level, "contribute"):
        return True
    return bool(publication.get("comments_open", True))


def may_see_all_comments(level: str | None, publication: dict) -> bool:
    """Editors always; everyone else only while "Comments are visible to
    everyone who can open it" (``comments_visible``) is on — otherwise they
    see only the threads they started."""
    return at_least(level, "manage") or bool(publication.get("comments_visible", True))


def audience_ok(publication: dict, group_ids: list[str] | None = None) -> bool:
    """Whether the artifact's backing account may still serve this sharing.

    Thin alias of :func:`src.artifacts.audience.audience_covers`, the one
    definition of the rule: the artifact's EFFECTIVE audience — its grant
    groups (``group_ids``, or the current grants when omitted) plus the
    ``Everyone`` group when ``instance``/``everyone`` or ``public``
    visibility opens it to every account — must fit inside the ``shared``
    backing account's ``artifact_audience``. ``viewer`` and ``none`` modes
    have no account to answer for and always pass.
    """
    from src.artifacts.audience import audience_covers

    return audience_covers(publication, group_ids)


def require_publication_level(required: str):
    """Dependency factory: ``(user, publication, level)`` or 404/403.

    404 (never 403) when the caller cannot see the publication at all — the
    same existence non-leak rule as ``app/api/sharing.py``."""

    def _dep(request: Request, user: Any = Depends(get_current_user)):
        from src.repositories import publications_repo

        pub = publications_repo().get(request.path_params["publication_id"])
        level = effective_level(user, pub) if pub else None
        if pub is None or level is None:
            raise HTTPException(status_code=404, detail={"error": "publication_not_found"})
        if not at_least(level, required):
            raise HTTPException(status_code=403, detail={"error": "insufficient_level", "required": required})
        return user, pub, level

    _dep.__qualname__ = f"require_publication_level.<locals>._dep[{required}]"
    return _dep
