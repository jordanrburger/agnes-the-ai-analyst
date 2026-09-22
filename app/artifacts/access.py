"""Who may do what to a publication — spec §7 in one place."""

from __future__ import annotations

from typing import Any

from fastapi import Depends, HTTPException, Request

from app.auth.dependencies import get_current_user
from app.auth.session_principal import PRINCIPAL_TYPES

LEVEL_ORDER: tuple[str, ...] = ("read", "contribute", "manage", "owner", "admin")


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


def may_submit_version(level: str | None, publication: dict) -> str | None:
    if at_least(level, "manage"):
        return "live"
    mode = publication["accept_versions_mode"]
    if mode == "anyone" and level is not None:
        return "proposed"
    if mode == "shared" and at_least(level, "contribute"):
        return "proposed"
    return None


def may_comment(level: str | None, publication: dict, *, is_guest: bool) -> bool:
    if is_guest:
        return True  # the invitation itself is the grant (spec §8.3)
    if at_least(level, "manage"):
        return True
    mode = publication["comments_mode"]
    if mode == "anyone":
        return level is not None
    if mode == "shared":
        return at_least(level, "contribute")
    return False


def audience_ok(publication: dict, group_ids: list[str]) -> bool:
    """Whether the artifact's backing account may still serve this sharing.

    Only ``shared`` mode has an account to answer for: it runs every query
    under a service account whose ``artifact_audience`` an admin sets, and
    ``group_ids`` are the groups the artifact is currently shared with. If
    the sharing has since grown beyond that audience — a manager added a
    group after the data settings were accepted — the account's authority
    would be reaching people the admin never signed it up for, so every data
    call stops until one of the two moves back.

    ``viewer`` mode has nothing to check (the rows are the reader's own) and
    ``none`` has no data at all.
    """
    if (publication.get("data_mode") or "none") != "shared":
        return True
    identity = publication.get("data_identity_user_id")
    if not identity:
        return False
    from src.repositories import users_repo

    audience = users_repo().artifact_audience(str(identity))
    if audience is None:  # not marked usable for artifacts at all
        return False
    return not (set(group_ids) - set(audience))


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
