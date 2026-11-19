from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any, Dict, List, Optional

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.auth.access import require_admin
from app.auth.dependencies import _get_db, get_current_user, require_session_token
from app.auth.token_scopes import SHAREPOINT_SITES_SCOPE, sharepoint_sites_scope
from app.resource_types import ResourceType
from connectors.sharepoint import site_registration
from connectors.sharepoint.graph_client import SharePointGraphError, get_site_by_path, list_drives
from src.service_accounts import is_service_account

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/sharepoint", tags=["sharepoint"])


admin_router = APIRouter(prefix="/api/admin/sharepoint", tags=["admin"])


class RegisterSiteBody(BaseModel):
    site_url: str = Field(..., min_length=1, max_length=2048)


class RegisteredSite(BaseModel):
    site_id: str
    name: Optional[str] = None
    site_url: Optional[str] = None
    collection_id: Optional[str] = None
    registered_at: Optional[str] = None


class RegisterSiteResult(RegisteredSite):
    created: bool


class RegisteredSiteList(BaseModel):
    items: List[RegisteredSite]


class RemoveSiteResult(BaseModel):
    site_id: str
    collection_id: Optional[str] = None
    files_purged: int


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"error": code, "message": message})


def require_site_registrar(
    connection_id: str,
    user: Any = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> Dict[str, Any]:
    from app.api.admin_sharepoint import _require_sharepoint_enabled, _sharepoint_connection_or_404
    from src.repositories import source_connections_repo

    if not site_registration.enabled():
        raise _error(404, "site_registration_disabled", "SharePoint site registration is off.")
    if isinstance(user, dict) and is_service_account(user):
        row = source_connections_repo().get(connection_id)
        allowed = (
            sharepoint_sites_scope(connection_id) in (user.get("token_scopes") or ())
            and row is not None
            and row.get("source_type") == "sharepoint"
            and user["id"] in site_registration.registration_config(row)["service_account_ids"]
        )
        if not allowed:
            raise _error(
                403,
                "not_a_site_registrar",
                f"Only an admin, or a service account this connection names with a {SHAREPOINT_SITES_SCOPE} "
                "token, may manage its sites.",
            )
        _require_sharepoint_enabled_without_admin()
        return row
    admin = require_admin(user=user, conn=conn)
    _require_sharepoint_enabled(admin)
    return _sharepoint_connection_or_404(connection_id)


def _require_sharepoint_enabled_without_admin() -> None:
    from app.instance_config import feature_enabled

    if not feature_enabled("sharepoint", "enabled", env_var="AGNES_SHAREPOINT_ENABLED", default=False):
        raise _error(409, "feature_disabled", "SharePoint is not enabled on this instance.")


def _site_key(url: Optional[str], *, strict: bool) -> Optional[tuple[str, str]]:
    from app.api.admin_sharepoint import _parse_site_url

    if not url:
        return None
    try:
        host, path = _parse_site_url(url)
    except HTTPException:
        if strict:
            raise
        return None
    return host, path.lower()


def _caller_id(user: Any) -> Optional[str]:
    return user.get("id") if isinstance(user, dict) else None


async def _resolve_site(row: Dict[str, Any], site_url: str) -> tuple[Dict[str, Any], List[str]]:
    from app.api.admin_sharepoint import _parse_site_url, _resolved_token

    hostname, site_path = _parse_site_url(site_url)
    token = await _resolved_token(row)
    try:
        site = await get_site_by_path(token, hostname, site_path)
        drives = await list_drives(token, site["id"])
    except SharePointGraphError as exc:
        if exc.status_code in site_registration.REVOKED_STATUSES:
            raise _error(
                409,
                "site_not_granted",
                "SharePoint refused this site: the app has no grant on it, or it does not exist. "
                "Grant the app access to the site (Sites.Selected), or check the URL.",
            ) from exc
        raise _error(502, "sharepoint_graph_error", str(exc)) from exc
    return site, [d["id"] for d in drives if d.get("id")]


def _new_site_scope(
    row: Dict[str, Any], site: Dict[str, Any], drive_ids: List[str], caller_id: Optional[str]
) -> Dict[str, Any]:
    from app.api.admin_sharepoint import _create_named_collection, _readopted_scope_collection_id

    connection_name = row.get("name") or str(row["id"])
    tombstone = ((row.get("config") or {}).get("retired_scope_collections") or {}).get(site["id"])
    collection_id = _readopted_scope_collection_id(tombstone) or _create_named_collection(
        name=site["name"], created_by=caller_id or "", connection_name=connection_name
    )
    return {
        "source_scope_id": site["id"],
        "display_path": site["name"],
        "anonymize": False,
        "collection_id": collection_id,
        "access_mode": "manual",
        "drive_id": None,
        "include_excluded_subtrees": False,
        "min_modified": None,
        site_registration.SCOPE_MARKER: {
            "site_url": site.get("web_url"),
            "registered_at": datetime.now(UTC).isoformat(),
            "registered_by": caller_id,
            "drive_ids": sorted(drive_ids),
        },
    }


def _preset_group_ids(row: Dict[str, Any]) -> List[str]:
    from src.repositories import user_groups_repo

    groups = user_groups_repo()
    existing = [gid for gid in site_registration.registration_config(row)["group_ids"] if groups.get(gid) is not None]
    if not existing:
        raise _error(
            409,
            "no_preset_groups",
            "This connection names no existing group to grant new sites to, so a new site would be visible only "
            "to admins. An admin sets them with `agnes admin sharepoint site registration --group`.",
        )
    return existing


def _grant_preset_groups(group_ids: List[str], collection_id: str, caller_id: Optional[str]) -> None:
    from app.api.admin_sharepoint import GRANT_SOURCE
    from src.repositories import resource_grants_repo

    grants = resource_grants_repo()
    for group_id in group_ids:
        grants.ensure_grant(
            group_id, ResourceType.COLLECTION.value, collection_id, assigned_by=caller_id, source=GRANT_SOURCE
        )


@router.get("/connections/{connection_id}/sites", response_model=RegisteredSiteList)
def list_registered_sites(row: Dict[str, Any] = Depends(require_site_registrar)) -> RegisteredSiteList:
    """The sites registered on this connection through this API, oldest first."""
    return RegisteredSiteList(
        items=[RegisteredSite(**site_registration.site_out(s)) for s in site_registration.registered_sites(row)]
    )


def _register(
    connection_id: str, row: Dict[str, Any], site: Dict[str, Any], drive_ids: List[str], caller_id: Optional[str]
) -> tuple[Dict[str, Any], bool]:
    from src.repositories import source_connections_repo

    group_ids = _preset_group_ids(row)
    created: Dict[str, Any] = {}

    def _with_site(rows: Any) -> Optional[List[Any]]:
        current = list(rows) if isinstance(rows, list) else []
        existing = next((r for r in current if isinstance(r, dict) and r.get("source_scope_id") == site["id"]), None)
        if existing is not None:
            created["scope"] = existing
            return None
        scope = _new_site_scope(row, site, drive_ids, caller_id)
        created["scope"] = scope
        created["new"] = True
        return [*current, scope]

    source_connections_repo().config_transform_key(connection_id, "scopes", _with_site)
    scope = created["scope"]
    registration = scope.get(site_registration.SCOPE_MARKER)
    if isinstance(registration, dict) and not registration.get("granted_at"):
        _grant_preset_groups(group_ids, scope["collection_id"], caller_id)
        site_registration.mark_granted(connection_id, site["id"])
    if created.get("new"):
        logger.info(
            "sharepoint connection %s: site %s registered -> collection %s",
            connection_id,
            site["id"],
            scope["collection_id"],
        )
    return scope, bool(created.get("new"))


@router.post(
    "/connections/{connection_id}/sites",
    status_code=201,
    response_model=RegisterSiteResult,
    responses={200: {"model": RegisterSiteResult, "description": "The site is already a scope; nothing changed."}},
)
async def register_site(
    connection_id: str,
    body: RegisterSiteBody,
    response: Response,
    row: Dict[str, Any] = Depends(require_site_registrar),
    user: Any = Depends(get_current_user),
) -> RegisterSiteResult:
    """Register a site the app is granted, by URL. Answers 201 with the new
    site, or 200 when the site is already a scope on this connection (no
    change). The site gets its own collection, named after the site and
    granted to the connection's preset groups; with no preset group the call
    answers 409 `no_preset_groups`. The next scheduled crawl picks it up."""
    await run_in_threadpool(_preset_group_ids, row)
    site, drive_ids = await _resolve_site(row, body.site_url)
    scope, is_new = await run_in_threadpool(_register, connection_id, row, site, drive_ids, _caller_id(user))
    if not is_new:
        response.status_code = 200
    out = site_registration.site_out(scope)
    if not out.get("site_url"):
        out["site_url"] = site.get("web_url")
    return RegisterSiteResult(**out, created=is_new)


@router.delete("/connections/{connection_id}/sites", response_model=RemoveSiteResult)
def remove_site(
    connection_id: str,
    site_id: Optional[str] = Query(None, max_length=512),
    site_url: Optional[str] = Query(None, max_length=2048),
    row: Dict[str, Any] = Depends(require_site_registrar),
) -> RemoveSiteResult:
    """Remove a registered site, by `site_id` or by the `site_url` it was
    registered with, and purge it: its scope, documents, chunks, extracted
    facts and collection. No Graph call, so it works after the grant is gone."""
    if not site_id and not site_url:
        raise _error(400, "site_required", "Name the site with site_id or site_url.")
    wanted = _site_key(site_url, strict=True) if site_url else None
    match = next(
        (
            s
            for s in site_registration.registered_sites(row)
            if (site_id and s.get("source_scope_id") == site_id)
            or (
                wanted is not None
                and _site_key((s.get(site_registration.SCOPE_MARKER) or {}).get("site_url"), strict=False) == wanted
            )
        ),
        None,
    )
    if match is None:
        raise _error(404, "site_not_registered", "No site registered through this API matches on this connection.")
    try:
        result = site_registration.purge_site(
            connection_id, str(match["source_scope_id"]), trigger="sharepoint_site_remove"
        )
    except site_registration.SiteCollectionShared as exc:
        raise _error(
            409,
            "site_collection_shared",
            "This site's collection also holds another scope's documents, so it cannot be purged by itself. "
            "An admin removes it from the connection's scopes instead.",
        ) from exc
    if result is None:
        raise _error(404, "site_not_registered", "No site registered through this API matches on this connection.")
    return RemoveSiteResult(
        site_id=result.source_scope_id, collection_id=result.collection_id, files_purged=result.files_purged
    )


class SiteRegistrationBody(BaseModel):
    service_account_ids: List[str] = Field(default_factory=list, max_length=20)
    group_ids: List[str] = Field(default_factory=list, max_length=50)


class SiteRegistrationOut(BaseModel):
    service_account_ids: List[str]
    group_ids: List[str]


class SiteRegistrarTokenBody(BaseModel):
    service_account_id: str = Field(..., min_length=1)
    expires_in_days: Optional[int] = Field(None, ge=1, le=365)


class SiteRegistrarTokenOut(BaseModel):
    id: str
    prefix: str
    token: str
    expires_at: Optional[str] = None


def _registration_connection(connection_id: str, admin: dict) -> Dict[str, Any]:
    from app.api.admin_sharepoint import _require_sharepoint_enabled, _sharepoint_connection_or_404

    _require_sharepoint_enabled(admin)

    if not site_registration.enabled():
        raise _error(404, "site_registration_disabled", "SharePoint site registration is off.")
    return _sharepoint_connection_or_404(connection_id)


def _unique(values: List[str]) -> List[str]:
    return list(dict.fromkeys(v.strip() for v in values if v and v.strip()))


@admin_router.put("/connections/{connection_id}/site-registration", response_model=SiteRegistrationOut)
def set_site_registration(
    connection_id: str,
    body: SiteRegistrationBody,
    admin: dict = Depends(require_admin),
) -> SiteRegistrationOut:
    """Name the service accounts that may register sites on this connection
    and the groups granted each new site's collection. Replaces both lists;
    the groups apply to sites registered from now on."""
    from src.repositories import source_connections_repo, user_groups_repo, users_repo

    _registration_connection(connection_id, admin)
    account_ids = _unique(body.service_account_ids)
    group_ids = _unique(body.group_ids)
    users = users_repo()
    not_service = [aid for aid in account_ids if not is_service_account(users.get_by_id(aid) or {})]
    if not_service:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "invalid_service_account_id",
                "service_account_ids": not_service,
                "message": "Only an existing service account may register sites.",
            },
        )
    groups = user_groups_repo()
    unknown = [gid for gid in group_ids if groups.get(gid) is None]
    if unknown:
        raise HTTPException(status_code=400, detail={"error": "invalid_group_id", "group_ids": unknown})
    source_connections_repo().config_transform_key(
        connection_id,
        "site_registration",
        lambda current: {
            **(current if isinstance(current, dict) else {}),
            "service_account_ids": account_ids,
            "group_ids": group_ids,
        },
    )
    return SiteRegistrationOut(service_account_ids=account_ids, group_ids=group_ids)


@admin_router.post(
    "/connections/{connection_id}/site-registration/tokens", status_code=201, response_model=SiteRegistrarTokenOut
)
def mint_site_registrar_token(
    connection_id: str,
    body: SiteRegistrarTokenBody,
    admin: dict = Depends(require_admin),
    _session_only: dict = Depends(require_session_token),
) -> SiteRegistrarTokenOut:
    """Mint a token carrying `write:sharepoint-sites` for a service account
    this connection names as a site registrar; returned once. Needs an
    interactive session, like every route that mints a durable token."""
    from app.api.tokens import CreateTokenRequest, mint_pat, server_token_name
    from src.audit_helpers import log_safe
    from src.repositories import users_repo
    from src.service_accounts import default_token_ttl_days

    row = _registration_connection(connection_id, admin)
    if body.service_account_id not in site_registration.registration_config(row)["service_account_ids"]:
        raise _error(
            409, "not_a_site_registrar", "Name this service account in the connection's site registration first."
        )
    account = users_repo().get_by_id(body.service_account_id)
    if not account or not is_service_account(account):
        raise HTTPException(status_code=404, detail="Service account not found")
    request = CreateTokenRequest(
        name=server_token_name(f"SharePoint site registration: {row.get('name') or connection_id}"),
        expires_in_days=body.expires_in_days or default_token_ttl_days(),
    )
    scope = sharepoint_sites_scope(connection_id)
    minted = mint_pat(account["id"], account["email"], request, scopes=[scope])
    log_safe(
        user_id=admin["id"],
        action="token.create",
        resource=f"token:{minted.id}",
        params={
            "name": request.name,
            "scopes": [scope],
            "for_user_id": account["id"],
            "connection_id": connection_id,
        },
    )
    return SiteRegistrarTokenOut(id=minted.id, prefix=minted.prefix, token=minted.token, expires_at=minted.expires_at)
