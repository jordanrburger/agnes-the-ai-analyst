from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping

from fastapi import Depends, HTTPException

from app.auth.dependencies import get_current_user
from app.auth.pat_resolver import _DATA_APP_ALLOWED_EXACT, _DATA_APP_ALLOWED_SUBTREES, _data_app_path_allowed
from src.service_accounts import is_service_account

READ_DATA_SCOPE = "read:data"
OWN_GROUPS_SCOPE = "write:own-groups"
USER_LOOKUP_SCOPE = "read:user-lookup"
SERVICE_PROBLEMS_SCOPE = "write:service-problems"
ACCESS_POLICIES_SCOPE = "write:access-policies"
ISSUE_CONNECTOR_SCOPE = "write:issue-connector"
SHAREPOINT_SITES_SCOPE = "write:sharepoint-sites"
MINTABLE_SCOPES = frozenset({READ_DATA_SCOPE})
SERVER_MINTED_SCOPES = frozenset({OWN_GROUPS_SCOPE, USER_LOOKUP_SCOPE, SERVICE_PROBLEMS_SCOPE, ACCESS_POLICIES_SCOPE})
DATA_APP_SCOPE_PREFIX = "data-app:"
OWN_GROUPS_PATH = "/api/own-groups"
USER_LOOKUP_PATH = "/api/users/lookup"
SERVICE_PROBLEMS_PATH = "/api/service-problems"
ACCESS_POLICIES_PATH = "/api/access-policies"
ISSUE_CONNECTOR_PATH_PREFIX = "/api/issue-connector/v1/"
SHAREPOINT_SITES_PATH_PREFIX = "/api/sharepoint/connections/"

_READ_METHODS = frozenset({"GET", "HEAD"})
_QUERY_METHODS = _READ_METHODS | {"POST"}


def _on_read_surface(method: str, path: str) -> bool:
    if path in _DATA_APP_ALLOWED_EXACT:
        return method in _QUERY_METHODS
    in_subtree = any(path == p or path.startswith(p + "/") for p in _DATA_APP_ALLOWED_SUBTREES)
    return in_subtree and method in _READ_METHODS


def _on_own_groups_surface(method: str, path: str) -> bool:
    return path == OWN_GROUPS_PATH or path.startswith(OWN_GROUPS_PATH + "/")


def _on_user_lookup_surface(method: str, path: str) -> bool:
    return path == USER_LOOKUP_PATH and method == "POST"


def _on_service_problems_surface(method: str, path: str) -> bool:
    return path == SERVICE_PROBLEMS_PATH and method == "PUT"


def _on_access_policies_surface(method: str, path: str) -> bool:
    if method == "POST" and path == ACCESS_POLICIES_PATH + "/context":
        return True
    table_id = path.removeprefix(ACCESS_POLICIES_PATH + "/")
    return method == "PUT" and table_id != path and bool(table_id) and "/" not in table_id


def _on_issue_connector_surface(method: str, path: str) -> bool:
    return path.startswith(ISSUE_CONNECTOR_PATH_PREFIX)


def sharepoint_sites_scope(connection_id: str) -> str:
    return f"{SHAREPOINT_SITES_SCOPE}:{connection_id}"


def _on_sharepoint_sites_surface(connection_id: str, method: str, path: str) -> bool:
    return path == f"{SHAREPOINT_SITES_PATH_PREFIX}{connection_id}/sites" and method in {"GET", "POST", "DELETE"}


_SURFACES: dict[str, Callable[[str, str], bool]] = {
    READ_DATA_SCOPE: _on_read_surface,
    OWN_GROUPS_SCOPE: _on_own_groups_surface,
    USER_LOOKUP_SCOPE: _on_user_lookup_surface,
    SERVICE_PROBLEMS_SCOPE: _on_service_problems_surface,
    ACCESS_POLICIES_SCOPE: _on_access_policies_surface,
    ISSUE_CONNECTOR_SCOPE: _on_issue_connector_surface,
}


def data_app_scope(slug: str) -> str:
    return f"{DATA_APP_SCOPE_PREFIX}{slug}"


def _on_data_app_surface(slug: str, method: str, path: str) -> bool:
    if path.startswith("/api/data-apps/"):
        return path.startswith(f"/api/data-apps/{slug}/") and _data_app_path_allowed(path)
    return _on_read_surface(method, path)


def _surface_of(scope_id: object) -> Callable[[str, str], bool] | None:
    text = str(scope_id)
    if text.startswith(DATA_APP_SCOPE_PREFIX):
        slug = text[len(DATA_APP_SCOPE_PREFIX) :]
        return (lambda method, path: _on_data_app_surface(slug, method, path)) if slug else None
    if text.startswith(SHAREPOINT_SITES_SCOPE + ":"):
        connection_id = text[len(SHAREPOINT_SITES_SCOPE) + 1 :]
        if not connection_id or "/" in connection_id:
            return None
        return lambda method, path: _on_sharepoint_sites_surface(connection_id, method, path)
    return _SURFACES.get(text)


def admits(scope_ids: Iterable[object], method: str, path: str) -> bool:
    return any(surface(method, path) for scope_id in scope_ids if (surface := _surface_of(scope_id)) is not None)


class InvalidTokenScope(ValueError):
    def __init__(self, scope_id: object):
        self.scope_id = scope_id
        if scope_id in SERVER_MINTED_SCOPES:
            super().__init__(f"{scope_id!r} is given only by Agnes to a job run's token: use {READ_DATA_SCOPE}")
        elif scope_id == ISSUE_CONNECTOR_SCOPE:
            super().__init__(
                f"{scope_id!r} is given only by Agnes to an Issue Connector's token: use {READ_DATA_SCOPE}"
            )
        elif str(scope_id).startswith(SHAREPOINT_SITES_SCOPE):
            super().__init__(
                f"{scope_id!r} is given only by Agnes to a SharePoint site registrar's token: use {READ_DATA_SCOPE}"
            )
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


def job_audit_context(user: Mapping[str, object]) -> dict[str, str]:
    scope = str(user.get("pat_scope") or "")
    run_id = user.get("job_run_id")
    if not run_id or not scope.startswith(DATA_APP_SCOPE_PREFIX):
        return {}
    return {"data_app_slug": scope[len(DATA_APP_SCOPE_PREFIX) :], "job_run_id": str(run_id)}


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
