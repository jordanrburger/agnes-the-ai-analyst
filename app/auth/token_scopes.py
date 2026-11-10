from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping

from fastapi import Depends, HTTPException

from app.auth.dependencies import get_current_user
from app.auth.pat_resolver import _DATA_APP_ALLOWED_EXACT, _DATA_APP_ALLOWED_SUBTREES
from src.service_accounts import is_service_account

READ_DATA_SCOPE = "read:data"
SYNC_GROUPS_SCOPE = "write:sync-groups"
SERVICE_PROBLEMS_SCOPE = "write:service-problems"
MINTABLE_SCOPES = frozenset({READ_DATA_SCOPE})
SERVER_MINTED_SCOPES = frozenset({SYNC_GROUPS_SCOPE, SERVICE_PROBLEMS_SCOPE})
SYNC_GROUPS_PATH = "/api/sync/groups"
SERVICE_PROBLEMS_PATH = "/api/service-problems"

_READ_METHODS = frozenset({"GET", "HEAD"})
_QUERY_METHODS = _READ_METHODS | {"POST"}


def _on_read_surface(method: str, path: str) -> bool:
    if path in _DATA_APP_ALLOWED_EXACT:
        return method in _QUERY_METHODS
    in_subtree = any(path == p or path.startswith(p + "/") for p in _DATA_APP_ALLOWED_SUBTREES)
    return in_subtree and method in _READ_METHODS


def _on_sync_groups_surface(method: str, path: str) -> bool:
    return path == SYNC_GROUPS_PATH or path.startswith(SYNC_GROUPS_PATH + "/")


def _on_service_problems_surface(method: str, path: str) -> bool:
    return path == SERVICE_PROBLEMS_PATH and method == "PUT"


_SURFACES: dict[str, Callable[[str, str], bool]] = {
    READ_DATA_SCOPE: _on_read_surface,
    SYNC_GROUPS_SCOPE: _on_sync_groups_surface,
    SERVICE_PROBLEMS_SCOPE: _on_service_problems_surface,
}


def admits(scope_ids: Iterable[object], method: str, path: str) -> bool:
    return any(surface(method, path) for scope_id in scope_ids if (surface := _SURFACES.get(str(scope_id))) is not None)


class InvalidTokenScope(ValueError):
    def __init__(self, scope_id: object):
        self.scope_id = scope_id
        if scope_id in SERVER_MINTED_SCOPES:
            super().__init__(f"{scope_id!r} is given only by Agnes to a job run's token: use {READ_DATA_SCOPE}")
        else:
            super().__init__(f"{scope_id!r} is not a token scope: use {READ_DATA_SCOPE}")


def scopes_of(token_row: Mapping[str, object]) -> list[str]:
    value = token_row.get("token_scopes")
    if isinstance(value, str):
        value = json.loads(value)
    return [str(scope_id) for scope_id in value] if isinstance(value, list) else []


def normalize_scopes(scope_ids: Iterable[object]) -> list[str]:
    folded: list[str] = []
    for scope_id in scope_ids:
        if scope_id not in MINTABLE_SCOPES:
            raise InvalidTokenScope(scope_id)
        if scope_id not in folded:
            folded.append(str(scope_id))
    return folded


def require_token_scope(scope_id: str) -> Callable[..., dict]:
    def dependency(user: dict = Depends(get_current_user)) -> dict:
        if not is_service_account(user) or scope_id not in (user.get("token_scopes") or ()):
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "token_scope_required",
                    "scope": scope_id,
                    "message": f"Only a service account token carrying the {scope_id} scope may call this.",
                },
            )
        return user

    return dependency
