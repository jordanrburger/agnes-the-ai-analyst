"""Admin endpoints for marketplace git repositories.

CRUD + on-demand "Sync now" mirroring the /api/users shape. Tokens supplied
through the admin UI are persisted to data/state/.env_overlay (same pattern
as /api/admin/configure for Keboola/BigQuery) — never stored in the DB.
"""

import logging
import os
import re
from datetime import datetime
from typing import Any, Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from app.auth.access import require_admin
from app.auth.dependencies import _get_db
from app.auth.super_admin import require_super_admin
from app.resource_types import ResourceType
from app.secrets import persist_overlay_token
from app.switches import switch_value
from src.marketplace import (
    MANIFEST_DIR_SWITCH,
    MarketplaceNotFound,
    MarketplaceNotSyncable,
    _strip_userinfo,
    delete_marketplace_dir,
    is_valid_ref,
    is_valid_slug,
    normalize_manifest_dir,
    parse_token_expiry,
    sync_marketplaces,
    sync_one,
    token_expiry,
    token_provenance,
    validate_clone_url,
)
from src.repositories import (
    audit_repo,
    marketplace_plugins_repo,
    marketplace_registry_repo,
    resource_grants_repo,
    use_pg,
    user_curated_subscriptions_repo,
)
from src.repository_errors import RequiresPostgresBackend

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/marketplaces", tags=["marketplaces"])


# ---------------------------------------------------------------------------
# Audit helper — same shape as app/api/users.py::_audit
# ---------------------------------------------------------------------------


def _audit(
    conn: duckdb.DuckDBPyConnection,
    actor_id: str,
    action: str,
    target_id: str,
    params: dict | None = None,
) -> None:
    try:
        safe_params = None
        if params:
            safe_params = {}
            for k, v in params.items():
                if isinstance(v, datetime):
                    safe_params[k] = v.isoformat()
                else:
                    safe_params[k] = v
        audit_repo().log(
            user_id=actor_id,
            action=action,
            resource=f"marketplace:{target_id}",
            params=safe_params,
        )
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------


class CreateMarketplaceRequest(BaseModel):
    name: str
    slug: str
    url: str
    branch: str | None = None
    # v87: pin to a fixed tag name or full 40-char commit SHA (#781).
    # Mutually exclusive with `branch` — validated in create_marketplace.
    ref: str | None = None
    manifest_dir: str | None = None
    description: str | None = None
    token: str | None = None
    token_expires_at: str | None = None
    # v32: required at create time. Surfaced on /marketplace cards + plugin
    # detail in place of the historical owner_todo placeholder. The plan
    # decision was to validate at the application layer (no DB NOT NULL)
    # so existing rows survive the schema migration without forcing all
    # admins to refill before the next request lands.
    curator_name: str | None = None
    curator_email: str | None = None


class UpdateMarketplaceRequest(BaseModel):
    name: str | None = None
    url: str | None = None
    branch: str | None = None
    # None = leave untouched; empty string = clear the pin; non-empty = set.
    # Mutually exclusive with `branch` — validated in update_marketplace.
    ref: str | None = None
    manifest_dir: str | None = None
    description: str | None = None
    # None = leave untouched; empty string = clear token; non-empty = rotate
    token: str | None = None
    token_expires_at: str | None = None
    # Either field None = leave untouched; non-empty string = update.
    # Empty string is treated the same as None on update so admins can't
    # accidentally null out a curator by submitting an empty form input.
    curator_name: str | None = None
    curator_email: str | None = None


class MarketplaceResponse(BaseModel):
    id: str
    name: str
    url: str
    branch: str | None = None
    # v87: currently-pinned tag/commit ref, if any (#781).
    ref: str | None = None
    manifest_dir: str | None = None
    description: str | None = None
    registered_by: str | None = None
    registered_at: str | None = None
    last_synced_at: str | None = None
    last_commit_sha: str | None = None
    last_error: str | None = None
    has_token: bool = False
    # TCRD-230: token provenance — the env var NAME (never the value) plus
    # who saved the PAT and when, projected from the audit trail
    # (marketplace.create carries has_token, marketplace.update carries
    # token: rotated/cleared). Rows older than the audit retention window
    # degrade to the env name alone.
    token_env: str | None = None
    token_set_by: str | None = None
    token_set_at: str | None = None
    token_expires_at: str | None = None
    token_expires_in_days: int | None = None
    token_expiry_status: Literal["ok", "expiring", "expired"] | None = None
    plugin_count: int = 0
    curator_name: str | None = None
    curator_email: str | None = None
    # Built-in rows (agnes-builtin, agnes-contributed) have no git remote:
    # surfaced so the admin table can drop the "Sync now" button instead of
    # offering an action the API refuses with 409.
    is_builtin: bool = False


# Liberal email regex — RFC 5322 is too permissive to be useful at the
# admin-form layer. Anchored, requires `local@domain.tld`, no whitespace,
# 1-254 chars total. Matches what /admin UI expects an admin to type.
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


def _validate_branch_ref_pair(branch: str | None, ref: str | None) -> None:
    """400 when `branch` and `ref` are both set, or `ref` is malformed.

    `ref` (tag name or full 40-char commit SHA) pins a marketplace to a
    fixed point in history; `branch` floats. The two are mutually
    exclusive (#781) — an admin who wants to switch from one to the other
    must explicitly clear the field they're leaving via an empty string.
    """
    if branch and ref:
        raise HTTPException(
            status_code=400,
            detail="branch and ref are mutually exclusive — clear one before setting the other",
        )
    if ref and not is_valid_ref(ref):
        raise HTTPException(
            status_code=400,
            detail="ref must be a valid tag name or a 40-character commit SHA",
        )


def _manifest_dir_or_400(value: str | None) -> str | None:
    try:
        manifest_dir = normalize_manifest_dir(value)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    if manifest_dir is not None and not switch_value(MANIFEST_DIR_SWITCH):
        raise HTTPException(
            status_code=400,
            detail=f"manifest_dir needs the {MANIFEST_DIR_SWITCH} switch, which is off on this instance",
        )
    if manifest_dir is not None and not use_pg():
        raise RequiresPostgresBackend("marketplace.manifest_dir")
    return manifest_dir


def _validate_clone_userinfo(url: str) -> None:
    """400 when the clone URL's ``user[:pass]@`` part is unusable.

    The username half is meaningful — it is the HTTP Basic username git sends
    for token auth, which hosts other than GitHub validate (``x-token-auth`` on
    Bitbucket Cloud, ``oauth2`` on GitLab). The password half is never accepted:
    this URL is stored verbatim in ``marketplace_registry.url``, echoed into the
    audit log and rendered in the admin table, so a secret belongs in the
    access-token field instead (persisted to ``.env_overlay``, never the DB).
    """
    try:
        validate_clone_url(url)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


def _parse_expiry_or_400(value: str | None) -> datetime | None:
    try:
        expires_at = parse_token_expiry(value)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    if expires_at is not None and expires_at <= datetime.now(expires_at.tzinfo):
        raise HTTPException(status_code=400, detail="token_expires_at must be in the future")
    return expires_at


def _require_expiry_storage() -> None:
    if not use_pg():
        raise RequiresPostgresBackend("marketplace.token_expires_at")


def _to_response(row: dict, plugin_count: int = 0, provenance: dict | None = None) -> MarketplaceResponse:
    token_env = row.get("token_env") or ""
    has_token = bool(token_env) and bool(os.environ.get(token_env, ""))
    prov = (provenance or {}) if has_token else {}
    expiry = token_expiry(row) if has_token else {"expires_at": None, "days_left": None, "status": None}
    return MarketplaceResponse(
        id=row["id"],
        name=row["name"],
        url=row["url"],
        branch=row.get("branch"),
        ref=row.get("ref"),
        manifest_dir=row.get("manifest_dir"),
        description=row.get("description"),
        registered_by=row.get("registered_by"),
        registered_at=str(row["registered_at"]) if row.get("registered_at") else None,
        last_synced_at=str(row["last_synced_at"]) if row.get("last_synced_at") else None,
        last_commit_sha=row.get("last_commit_sha"),
        last_error=row.get("last_error"),
        has_token=has_token,
        token_env=token_env or None,
        token_set_by=prov.get("set_by"),
        token_set_at=prov.get("set_at"),
        token_expires_at=expiry["expires_at"],
        token_expires_in_days=expiry["days_left"],
        token_expiry_status=expiry["status"],
        plugin_count=plugin_count,
        curator_name=row.get("curator_name"),
        curator_email=row.get("curator_email"),
        is_builtin=bool(row.get("is_builtin")),
    )


class PluginResponse(BaseModel):
    name: str
    description: str | None = None
    version: str | None = None
    author_name: str | None = None
    homepage: str | None = None
    category: str | None = None
    source_type: str | None = None
    source_spec: Any | None = None
    # v78: surfaced so the admin Details modal renders the "Disable plugin"
    # toggle.
    #
    # ``is_system`` used to ride beside it, driving a SYSTEM pill and a
    # "Mark as system" button on the same modal. Both are gone: this page
    # says what EXISTS on the instance, /admin/access says who gets it, and
    # one writer of grants is what keeps the two from drifting apart.
    admin_disabled: bool = False
    # Curator-side lifecycle, read on demand from the cloned repo's
    # marketplace-metadata.json (not persisted): the Details modal renders a
    # DEPRECATED pill + the curator's note. The sync pipeline is what acts on
    # the flag (auto-disable); this is display only.
    deprecated: bool = False
    deprecation_note: str | None = None
    replacement: str | None = None


# ---------------------------------------------------------------------------
# Token env-var naming
# ---------------------------------------------------------------------------
#
# Read-modify-write of `.env_overlay` lives in `app.secrets.persist_overlay_token`
# (single shared helper with a process-wide lock). Multiple admins clicking
# Save in /admin/marketplaces + /admin/server-config concurrently must not
# corrupt the overlay file.


def _token_env_name(slug: str) -> str:
    """Derive a conventional env-var name from a slug.

    "foundry-ai" -> "AGNES_MARKETPLACE_FOUNDRY_AI_TOKEN"
    """
    normalized = slug.upper().replace("-", "_")
    return f"AGNES_MARKETPLACE_{normalized}_TOKEN"


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("", response_model=list[MarketplaceResponse])
def list_marketplaces(
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    counts = marketplace_plugins_repo().count_by_marketplace()
    rows = marketplace_registry_repo().list_all()
    # One audit read for the whole table, not one per row (TCRD-230).
    provenance = token_provenance([r["id"] for r in rows])
    return [_to_response(row, counts.get(row["id"], 0), provenance.get(row["id"])) for row in rows]


@router.get("/{marketplace_id}/plugins", response_model=list[PluginResponse])
def list_plugins(
    marketplace_id: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Return the cached plugin list for a marketplace.

    Rows come from `marketplace_plugins`, which is refreshed from
    `.claude-plugin/marketplace.json` on every successful sync. An
    unsynced marketplace will return an empty list.
    """
    if not marketplace_registry_repo().get(marketplace_id):
        raise HTTPException(status_code=404, detail="marketplace not found")
    rows = marketplace_plugins_repo().list_for_marketplace(marketplace_id)

    # Curator-side deprecation is read from the cloned working tree at request
    # time (same read-on-demand contract as the rich detail-page fields) so a
    # curator commit shows up on the next modal open, not the next sync.
    #
    # `marketplace_id` is a Starlette `[^/]+` path param used verbatim to build
    # a filesystem root, so it gets the at-use containment check the security
    # playbook mandates alongside the at-ingest one — the registry lookup above
    # already implies a valid slug today, but this call site must not silently
    # become traversable if a future registry writer skips slug validation.
    from app.utils import get_marketplaces_dir
    from src.marketplace import is_safe_plugin_name
    from src.marketplace_metadata import plugin_deprecation, read_marketplace_metadata

    if not is_safe_plugin_name(marketplace_id or ""):
        raise HTTPException(status_code=404, detail="marketplace not found")
    metadata = read_marketplace_metadata(get_marketplaces_dir() / marketplace_id)
    return [
        PluginResponse(
            name=r["name"],
            description=r.get("description"),
            version=r.get("version"),
            author_name=r.get("author_name"),
            homepage=r.get("homepage"),
            category=r.get("category"),
            source_type=r.get("source_type"),
            source_spec=r.get("source_spec"),
            admin_disabled=bool(r.get("admin_disabled")),
            **plugin_deprecation(metadata, r["name"]),
        )
        for r in rows
    ]


@router.post("", response_model=MarketplaceResponse, status_code=201)
async def create_marketplace(
    payload: CreateMarketplaceRequest,
    request: Request,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    if payload.token:
        await run_in_threadpool(require_super_admin, user, conn)
    slug = (payload.slug or "").strip().lower()
    if not is_valid_slug(slug):
        raise HTTPException(
            status_code=400,
            detail="slug must match [a-z0-9][a-z0-9_-]{0,63} (1-64 chars, start with alnum)",
        )
    if not (payload.url or "").strip().lower().startswith("https://"):
        raise HTTPException(status_code=400, detail="url must start with https://")
    # SSRF guard (audit L2): this URL is git-cloned server-side on the nightly
    # sync, so reject hosts that resolve to a private/reserved network — the
    # same check the other URL-bearing admin fields already run.
    from app.api.admin import _validate_url_not_private

    _validate_url_not_private(payload.url.strip(), field_name="url")
    _validate_clone_userinfo(payload.url.strip())
    if not (payload.name or "").strip():
        raise HTTPException(status_code=400, detail="name is required")

    branch = (payload.branch or "").strip() or None
    ref = (payload.ref or "").strip() or None
    _validate_branch_ref_pair(branch, ref)
    manifest_dir = _manifest_dir_or_400(payload.manifest_dir)

    # v32: curator is mandatory at create time. Validation lives here (not in
    # DB schema) so legacy rows that pre-date the column survive — admins
    # patch them via the edit modal at their leisure.
    curator_name = (payload.curator_name or "").strip()
    curator_email = (payload.curator_email or "").strip()
    if not curator_name:
        raise HTTPException(
            status_code=400,
            detail="curator_name is required",
        )
    if not curator_email:
        raise HTTPException(
            status_code=400,
            detail="curator_email is required",
        )
    if not _EMAIL_RE.match(curator_email):
        raise HTTPException(
            status_code=400,
            detail="curator_email is not a valid email address",
        )

    repo = marketplace_registry_repo()
    if repo.get(slug):
        raise HTTPException(status_code=409, detail=f"marketplace '{slug}' already exists")

    expires_at = _parse_expiry_or_400(payload.token_expires_at)
    if expires_at is not None:
        if not payload.token:
            raise HTTPException(status_code=400, detail="token_expires_at requires token")
        _require_expiry_storage()

    token_env: str | None = None
    if payload.token:
        token_env = _token_env_name(slug)
        persist_overlay_token(token_env, payload.token)

    repo.register(
        id=slug,
        name=payload.name.strip(),
        url=payload.url.strip(),
        branch=branch,
        ref=ref,
        token_env=token_env,
        description=payload.description,
        registered_by=user.get("email"),
        curator_name=curator_name,
        curator_email=curator_email,
    )
    if expires_at is not None:
        repo.set_token_expiry(slug, expires_at)
    if manifest_dir is not None:
        repo.set_manifest_dir(slug, manifest_dir)
    _audit(
        conn,
        user["id"],
        "marketplace.create",
        slug,
        {
            "url": payload.url,
            "has_token": bool(payload.token),
            "token_expires_at": expires_at.isoformat() if expires_at else None,
            "manifest_dir": manifest_dir,
        },
    )
    return _to_response(repo.get(slug), provenance=token_provenance([slug]).get(slug))


@router.patch("/{marketplace_id}", response_model=MarketplaceResponse)
async def update_marketplace(
    marketplace_id: str,
    payload: UpdateMarketplaceRequest,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    repo = marketplace_registry_repo()
    existing = repo.get(marketplace_id)
    if not existing:
        raise HTTPException(status_code=404, detail="marketplace not found")

    repoints_bound_token = bool(
        existing.get("token_env") and payload.url is not None and payload.url.strip() != existing["url"]
    )
    if payload.token is not None or repoints_bound_token:
        await run_in_threadpool(require_super_admin, user, conn)

    # Start with the existing row; override fields the caller provided.
    updated = {
        "id": existing["id"],
        "name": existing["name"],
        "url": existing["url"],
        "branch": existing.get("branch"),
        "ref": existing.get("ref"),
        "token_env": existing.get("token_env"),
        "description": existing.get("description"),
        "registered_by": existing.get("registered_by"),
        "curator_name": existing.get("curator_name"),
        "curator_email": existing.get("curator_email"),
    }
    changed: dict = {}
    if payload.name is not None:
        if not payload.name.strip():
            raise HTTPException(status_code=400, detail="name cannot be empty")
        updated["name"] = payload.name.strip()
        changed["name"] = updated["name"]
    if payload.url is not None:
        url = payload.url.strip()
        if not url.lower().startswith("https://"):
            raise HTTPException(status_code=400, detail="url must start with https://")
        from app.api.admin import _validate_url_not_private

        _validate_url_not_private(url, field_name="url")  # SSRF guard (audit L2)
        _validate_clone_userinfo(url)
        updated["url"] = url
        changed["url"] = url
    if payload.branch is not None:
        updated["branch"] = payload.branch.strip() or None
        changed["branch"] = updated["branch"]
    if payload.ref is not None:
        updated["ref"] = payload.ref.strip() or None
        changed["ref"] = updated["ref"]
    # Re-checked after merging both fields (not just when one of them was
    # just touched) — an admin who only PATCHes `branch` while a `ref` pin
    # from an earlier request is still on the row must also be caught here.
    _validate_branch_ref_pair(updated["branch"], updated["ref"])
    manifest_dir_change: tuple[str | None] | None = None
    if payload.manifest_dir is not None:
        manifest_dir_change = (_manifest_dir_or_400(payload.manifest_dir),)
    if payload.description is not None:
        updated["description"] = payload.description
        changed["description"] = payload.description

    # Curator fields: empty-string treated as "no change" so an admin
    # editing only the URL doesn't accidentally null out curator metadata.
    if payload.curator_name is not None and payload.curator_name.strip():
        updated["curator_name"] = payload.curator_name.strip()
        changed["curator_name"] = updated["curator_name"]
    if payload.curator_email is not None and payload.curator_email.strip():
        if not _EMAIL_RE.match(payload.curator_email.strip()):
            raise HTTPException(
                status_code=400,
                detail="curator_email is not a valid email address",
            )
        updated["curator_email"] = payload.curator_email.strip()
        changed["curator_email"] = updated["curator_email"]

    expiry_change: tuple[datetime | None] | None = None
    if payload.token is not None:
        # None = untouched; "" = clear token_env binding; non-empty = rotate.
        if payload.token == "":
            if updated["token_env"]:
                persist_overlay_token(updated["token_env"], "")
            updated["token_env"] = None
            changed["token"] = "cleared"
            expiry_change = (None,)
        else:
            expires_at = _parse_expiry_or_400(payload.token_expires_at)
            if expires_at is not None:
                _require_expiry_storage()
            env_name = _token_env_name(marketplace_id)
            persist_overlay_token(env_name, payload.token)
            updated["token_env"] = env_name
            changed["token"] = "rotated"
            expiry_change = (expires_at,)
    elif payload.token_expires_at is not None:
        expires_at = _parse_expiry_or_400(payload.token_expires_at)
        if expires_at is not None:
            if not updated["token_env"]:
                raise HTTPException(status_code=400, detail="token_expires_at requires a stored token")
            _require_expiry_storage()
        expiry_change = (expires_at,)

    # Mandatory curator on UPDATE too — legacy rows that pre-date v32 have
    # NULL curator and survive the migration, but the moment an admin opens
    # the edit modal they must fill the gap. The previous PATCH flow let
    # URL/description tweaks persist indefinitely with OWNER_TODO_PLACEHOLDER
    # showing on every /marketplace card. The DB column itself stays nullable
    # so untouched legacy rows are not broken.
    if not (updated.get("curator_name") or "").strip():
        raise HTTPException(
            status_code=400,
            detail="curator_name is required",
        )
    if not (updated.get("curator_email") or "").strip():
        raise HTTPException(
            status_code=400,
            detail="curator_email is required",
        )

    repo.register(
        id=updated["id"],
        name=updated["name"],
        url=updated["url"],
        branch=updated["branch"],
        ref=updated["ref"],
        token_env=updated["token_env"],
        description=updated["description"],
        registered_by=updated["registered_by"],
        curator_name=updated["curator_name"],
        curator_email=updated["curator_email"],
    )
    if expiry_change is not None and (expiry_change[0] is not None or existing.get("token_expires_at") is not None):
        repo.set_token_expiry(marketplace_id, expiry_change[0])
        changed["token_expires_at"] = expiry_change[0].isoformat() if expiry_change[0] else None
    if manifest_dir_change is not None and manifest_dir_change[0] != existing.get("manifest_dir"):
        repo.set_manifest_dir(marketplace_id, manifest_dir_change[0])
        changed["manifest_dir"] = manifest_dir_change[0]
    _audit(conn, user["id"], "marketplace.update", marketplace_id, changed)
    counts = marketplace_plugins_repo().count_by_marketplace()
    return _to_response(
        repo.get(marketplace_id),
        counts.get(marketplace_id, 0),
        token_provenance([marketplace_id]).get(marketplace_id),
    )


@router.delete("/{marketplace_id}", status_code=204)
async def delete_marketplace(
    marketplace_id: str,
    purge: bool = False,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    repo = marketplace_registry_repo()
    existing = repo.get(marketplace_id)
    if not existing:
        raise HTTPException(status_code=404, detail="marketplace not found")

    # A built-in row is not an admin-registered pointer that can be dropped and
    # re-added: `agnes-builtin` is re-seeded from the wheel on every boot (so the
    # delete is a no-op the next restart undoes), and the contributed
    # marketplace has NO re-seed at all — with `purge=true` its locally written
    # skills are gone for good, which is the same content-destroying shape as
    # the sync bug this release fixes. Retiring built-in content is what the
    # per-plugin disable is for; it drops a plugin from every served surface
    # without touching the row or the disk.
    if existing.get("is_builtin"):
        raise HTTPException(
            status_code=409,
            detail=(
                f"marketplace {marketplace_id!r} is built-in and cannot be deleted — its content "
                "ships with the instance (or is written locally) and has no registered remote. "
                "To retire its content, disable the individual plugins instead "
                "(POST /api/marketplaces/{marketplace_id}/plugins/{plugin_name}/disable)."
            ),
        )

    # Also clear any overlay token binding so a re-created marketplace of the
    # same slug doesn't accidentally inherit the old PAT.
    if existing.get("token_env"):
        persist_overlay_token(existing["token_env"], "")

    repo.unregister(marketplace_id)
    # Drop cached plugin rows and any resource grants that reference plugins
    # from this marketplace. Routed through the repo factory so the deletes hit
    # the ACTIVE backend (PG / DuckDB) — a raw conn.execute on the
    # Depends(_get_db) connection runs against the always-DuckDB system file and
    # silently no-ops on a Postgres instance, orphaning the plugins + grants in
    # PG (#518 backend-split). The repos match the marketplace slug via
    # split_part(resource_id, '/', 1) rather than a LIKE prefix, so a slug
    # containing '_' can't drop a sibling marketplace's grants.
    try:
        marketplace_plugins_repo().clear_for_marketplace(marketplace_id)
        resource_grants_repo().delete_for_marketplace_plugins(marketplace_id)
        # Drop user subscriptions to plugins from this marketplace so a
        # re-registered slug doesn't inherit stale subscribe state.
        user_curated_subscriptions_repo().delete_for_marketplace(marketplace_id)
    except Exception as e:
        logger.warning("cleanup for marketplace %s failed: %s", marketplace_id, e)
    purged = False
    if purge:
        try:
            purged = delete_marketplace_dir(marketplace_id)
        except Exception as e:
            logger.warning("delete_marketplace_dir(%s) failed: %s", marketplace_id, e)

    _audit(
        conn,
        user["id"],
        "marketplace.delete",
        marketplace_id,
        {"purged_disk": purged},
    )


class MarketplaceSyncResponse(BaseModel):
    """Return shape of a single-marketplace on-demand sync."""

    id: str
    name: str
    action: Literal["clone", "update"]
    commit: str
    path: str
    plugin_count: int
    token_warning: str | None = None


@router.post("/{marketplace_id}/sync", response_model=MarketplaceSyncResponse)
def trigger_sync(
    marketplace_id: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Sync one marketplace on demand ("Sync now" in the admin UI).

    Declared ``def`` (not ``async def``) for the same reason as
    :func:`trigger_sync_all` below — ``sync_one`` does blocking I/O
    (subprocess git clone/fetch, DuckDB writes, the module-wide sync lock)
    and would freeze the event loop for the duration of the sync if it ran
    on the asyncio thread.
    """
    try:
        result = sync_one(marketplace_id)
    except MarketplaceNotFound as exc:
        raise HTTPException(status_code=404, detail="marketplace not found") from exc
    except MarketplaceNotSyncable as e:
        # 409, not 500: the row exists and is healthy — the action simply does
        # not apply to it. Nothing was touched, so no sync_failed audit row and
        # no `last_error` stamp (which the nightly sync would never clear,
        # leaving the built-in row permanently red in the admin table and
        # "error" in the marketplace-health report).
        raise HTTPException(status_code=409, detail=str(e)) from e
    except ValueError as e:
        # 400, not 500: a ValueError here is bad-input-shaped (e.g. a
        # malformed config value), not a sync-time failure.
        _audit(conn, user["id"], "marketplace.sync_failed", marketplace_id, {"error": str(e)})
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        _audit(conn, user["id"], "marketplace.sync_failed", marketplace_id, {"error": str(e)})
        row = marketplace_registry_repo().get(marketplace_id)
        repo_url = _strip_userinfo(row["url"]) if row else marketplace_id
        raise HTTPException(status_code=502, detail=f"marketplace repository {repo_url} could not be synced") from e
    _audit(
        conn,
        user["id"],
        "marketplace.sync",
        marketplace_id,
        {"commit": result["commit"], "action": result["action"]},
    )
    return result


@router.post("/sync-all")
def trigger_sync_all(
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Sync every registered marketplace.

    Wired up so the scheduler service can drive the nightly refresh over
    HTTP. The previous implementation called ``src.marketplace.sync_marketplaces``
    in-process from the scheduler container, which conflicted with the app's
    long-lived ``system.duckdb`` handle (DuckDB allows only one writer per
    file across processes). Routing through the app inherits the existing
    connection without contention.

    Declared ``def`` (not ``async def``) so FastAPI runs it in a thread
    pool — :func:`sync_marketplaces` does blocking I/O (subprocess git
    clones with ``GIT_TIMEOUT_SEC=300`` per repo, DuckDB writes, a
    process-wide threading.Lock) and would freeze the event loop for the
    duration of a bulk sync if it ran on the asyncio thread. Health
    checks, login redirects, and every other concurrent request keep
    serving while the bulk sync churns through the registry.

    One audit row per call summarizes the outcome — per-marketplace details
    live in ``marketplace_registry`` and the per-call result payload below.
    """
    result = sync_marketplaces()
    # _audit appends "marketplace:" to the target id when writing the
    # resource column. "_all" produces "marketplace:_all" — a stable,
    # greppable sentinel for bulk-sync rows; the real per-marketplace
    # commit/error breakdown is in the params payload.
    _audit(
        conn,
        user["id"],
        "marketplace.sync_all",
        "_all",
        {
            "synced": [r.get("id") for r in result.get("synced", [])],
            "errors": [{"id": e.get("id"), "error": e.get("error")} for e in result.get("errors", [])],
        },
    )
    return result


# ---------------------------------------------------------------------------
# Served-marketplace cache
#
# `POST`/`DELETE /{marketplace_id}/plugins/{plugin_name}/system` lived here.
# They wrote `marketplace_plugins.is_system` — "every account gets this
# plugin, automatically" — which made this page a second writer of
# distribution alongside /admin/access, with its own vocabulary for the tier
# Access already called Automatic. The flag is now an ordinary grant
# (`scope='everyone'`, `requirement='required'`), written where every other
# grant is written. This page keeps the one decision that is genuinely its
# own: whether the plugin is available on this instance at all.
# ---------------------------------------------------------------------------


def _invalidate_marketplace_etag() -> None:
    """Drop the served-marketplace ETag cache so the next ZIP / git fetch
    rehashes against the current RBAC view. Best-effort — the cache layer
    survives an import error during early startup."""
    try:
        from app.marketplace_server import packager

        packager.invalidate_etag_cache()
    except Exception:
        logger.exception("failed to invalidate marketplace etag cache")


# ---------------------------------------------------------------------------
# Per-plugin admin disable (v77 built-in marketplace)
# ---------------------------------------------------------------------------


class DisablePluginRequest(BaseModel):
    """Optional body of the disable endpoint.

    ``revoke_grants=True`` turns the disable into a one-action retirement:
    every ``marketplace_plugin`` grant on the plugin is deleted in the same
    call. Without it (or with no body at all — the pre-existing call shape)
    grants are left intact, so a later re-enable restores the plugin for the
    same groups.
    """

    revoke_grants: bool = False


class AdminDisableResponse(BaseModel):
    """Return shape of the enable/disable plugin endpoints."""

    marketplace_id: str
    plugin_name: str
    admin_disabled: bool
    # Number of resource_grants rows deleted by ``revoke_grants=True``;
    # always 0 on enable and on a plain disable.
    revoked_grants: int = 0


@router.post(
    "/{marketplace_id}/plugins/{plugin_name}/disable",
    response_model=AdminDisableResponse,
)
async def disable_plugin(
    marketplace_id: str,
    plugin_name: str,
    payload: DisablePluginRequest | None = None,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Admin-disable a plugin instance-wide.

    Disabled plugins are filtered from the served feed for all callers
    regardless of their RBAC grants — including an everyone-scoped grant,
    which is what makes this an availability switch rather than a
    distribution one. Distinct from per-user opt-outs. Primarily intended
    for built-in plugins (is_builtin=TRUE registry row), but works on any
    registered plugin.

    Optional JSON body ``{"revoke_grants": true}`` additionally deletes every
    group grant on the plugin (one-action retirement) — without it the grants
    stay, so re-enabling restores the plugin for the same groups. The response
    reports the number of grants removed as ``revoked_grants``.
    """
    if not marketplace_registry_repo().get(marketplace_id):
        raise HTTPException(status_code=404, detail="marketplace not found")
    found = marketplace_plugins_repo().set_admin_disabled(marketplace_id, plugin_name, True)
    if not found:
        raise HTTPException(status_code=404, detail="plugin not found")
    requested = payload is not None and payload.revoke_grants
    revoked = 0
    if requested:
        # Exact-equality delete on the composed resource_id — no prefix/LIKE
        # hazard (unlike delete_for_marketplace_plugins), and neither half can
        # contain '/': slugs are charset-validated at registration and plugin
        # names at sync ingestion (is_safe_plugin_name).
        revoked = resource_grants_repo().delete_by_resource(
            ResourceType.MARKETPLACE_PLUGIN.value,
            f"{marketplace_id}/{plugin_name}",
        )
    # Both keys always logged: a retirement that found zero grants and a plain
    # disable are different admin intents and must not produce identical audit
    # rows (`revoked_grants` alone cannot tell them apart).
    _audit(
        conn,
        user["id"],
        "marketplace.plugin.disable",
        f"{marketplace_id}/{plugin_name}",
        {"revoke_grants_requested": requested, "revoked_grants": revoked},
    )
    _invalidate_marketplace_etag()
    return AdminDisableResponse(
        marketplace_id=marketplace_id,
        plugin_name=plugin_name,
        admin_disabled=True,
        revoked_grants=revoked,
    )


@router.post(
    "/{marketplace_id}/plugins/{plugin_name}/enable",
    response_model=AdminDisableResponse,
)
async def enable_plugin(
    marketplace_id: str,
    plugin_name: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Re-enable a previously admin-disabled plugin.

    Restores the plugin to the served feed for callers who hold a resource_grant.
    """
    if not marketplace_registry_repo().get(marketplace_id):
        raise HTTPException(status_code=404, detail="marketplace not found")
    found = marketplace_plugins_repo().set_admin_disabled(marketplace_id, plugin_name, False)
    if not found:
        raise HTTPException(status_code=404, detail="plugin not found")
    _audit(conn, user["id"], "marketplace.plugin.enable", f"{marketplace_id}/{plugin_name}", None)
    _invalidate_marketplace_etag()
    return AdminDisableResponse(marketplace_id=marketplace_id, plugin_name=plugin_name, admin_disabled=False)
