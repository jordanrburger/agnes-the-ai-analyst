"""Admin REST API for the external SSO login config (design 2026-08-28).

  - GET    /api/admin/sso/config               — config status (never the secret)
  - PUT    /api/admin/sso/config               — upsert (validated; enable-guarded)
  - PUT    /api/admin/sso/client-secret        — set / rotate (write-only)
  - DELETE /api/admin/sso/client-secret        — clear (last-login-door guarded)
  - DELETE /api/admin/sso/config               — delete config, KEEP identities
  - POST   /api/admin/sso/test-config          — server-side discovery probe
  - GET    /api/admin/sso/test-result          — this session's last test sign-in result
  - GET    /api/admin/sso/identities           — paginated linked identities
  - DELETE /api/admin/sso/identities/{user_id} — admin unlink (hard delete)

All gated by ``require_admin``. The client secret lives only in the request
body -> Fernet-encrypted at rest on the ``sso_config`` row. It is never
returned by any endpoint and never placed in an audit record (audit params
are empty, cloning the ``admin_slack_secrets`` contract).

The backing repos are PG-only (A3 ratchet): on a DuckDB-backed instance the
``*_repo()`` factories raise ``RequiresPostgresBackend``, which the app-wide
handler translates to a typed 501 — these routes are listed in the parity
sweeps' ``_PG_ONLY_ROUTE_EXEMPTIONS``.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.auth import sso_presets
from app.auth.access import require_admin
from app.auth.super_admin import require_super_admin
from app.cursor import MAX_OFFSET
from app.secrets_vault import VaultKeyNotConfiguredError, vault_key_configured
from src.repositories import audit_repo, sso_config_repo, user_external_identities_repo

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/admin/sso", tags=["admin-sso"])

_IDENTITIES_PAGE_DEFAULT = 50
_IDENTITIES_PAGE_MAX = 200
_DISCOVERY_TIMEOUT_SECONDS = 10.0


class SsoConfigBody(BaseModel):
    """``preset`` picks the identity provider: ``entra`` (locate it by
    ``tenant_id``), ``okta`` or ``generic`` (locate it by ``issuer``, an
    absolute https URL). Only the locator the preset uses is read."""

    preset: str = sso_presets.ENTRA
    tenant_id: str | None = None
    issuer: str | None = None
    client_id: str
    display_name: str = Field(
        description="Provider name, shown on the login page as “Continue with <name>” — the name only, e.g. Okta"
    )
    allowed_email_domains: list[str]
    enabled: bool = False


class SsoSecretBody(BaseModel):
    value: str


class SsoIdpRegistration(BaseModel):
    """What the identity provider's admin registers for one preset."""

    preset: str
    label: str
    app_type: str
    redirect_uri: str
    scopes: str
    subject_claim: str
    realm_claim: str
    required_claims: list[str]
    assignment: str
    admin_enters: str


class SsoConfigStatus(BaseModel):
    """Config status for the admin panel. Never carries the client secret."""

    configured: bool
    enabled: bool
    preset: str | None
    provider_type: str | None
    tenant_id: str | None
    issuer: str | None
    client_id: str | None
    display_name: str | None
    allowed_email_domains: list[str]
    has_client_secret: bool
    vault_key_configured: bool
    updated_at: Any = None
    updated_by: str | None
    idp_registration: dict[str, SsoIdpRegistration]


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) else (None if value is None else str(value))


class SsoTestConfigResult(BaseModel):
    """Outcome of the discovery probe: ``ok`` plus ``error`` on a failure, or the
    provider's published endpoints on success. Keys a branch does not set are absent."""

    ok: bool
    preset: str | None = None
    error: str | None = None
    issuer: str | None = None
    authorization_endpoint: str | None = None
    token_endpoint: str | None = None


def _audit(actor_id: str, action: str, resource: str) -> None:
    """Best-effort audit row. Params are intentionally empty — the secret
    value never enters the audit record (mirrors ``admin_slack_secrets``)."""
    try:
        audit_repo().log(user_id=actor_id, action=action, resource=resource, params={})
    except Exception:
        logger.warning("audit log failed for %s/%s", action, resource)


def _tenant_problem(tenant_id: str) -> str | None:
    """The imported single-tenant validator, with its env-var-era wording
    re-pointed at this API's field name."""
    from app.auth.providers.microsoft import tenant_id_error

    problem = tenant_id_error(tenant_id)
    return problem.replace("MICROSOFT_TENANT_ID", "tenant_id") if problem else None


def _refuse_if_last_login_door(actor_hint: str) -> None:
    """422 when this operation would turn off the ONLY usable login door.

    Fires only when ``sso`` currently IS a usable door (allowed + available)
    — removing an already-unusable config changes nothing and is never
    refused. The break-glass path is documented, not built: the
    ``AGNES_AUTH_PROVIDERS`` env override plus the registry's password/email
    rescue let an operator with server access reopen a door.
    """
    from app.auth import provider_registry
    from app.auth.providers import sso as sso_provider

    if not (provider_registry.provider_allowed("sso") and sso_provider.is_available()):
        return
    if provider_registry.any_login_door_usable_besides("sso"):
        return
    raise HTTPException(
        status_code=422,
        detail=(
            f"last_login_door: {actor_hint} would leave this instance with no usable "
            "sign-in method — SSO is currently the only login door (no other provider "
            "is allowed and configured, and no user holds a password). Open another "
            "door first (e.g. set a password for an admin, or widen auth.providers)."
        ),
    )


def _locator_problem(body: SsoConfigBody) -> str | None:
    if sso_presets.uses_issuer(body.preset):
        return sso_presets.issuer_error(body.issuer)
    return _tenant_problem(body.tenant_id or "")


def _registration(preset: str, request: Request) -> dict:
    return sso_presets.idp_registration(preset, str(request.url_for("sso_callback")))


def _config_response(request: Request) -> dict:
    cfg = sso_config_repo().get_config()
    if cfg is None:
        return {
            "configured": False,
            "enabled": False,
            "preset": None,
            "provider_type": None,
            "tenant_id": None,
            "issuer": None,
            "client_id": None,
            "display_name": None,
            "allowed_email_domains": [],
            "has_client_secret": False,
            "vault_key_configured": vault_key_configured(),
            "updated_at": None,
            "updated_by": None,
            "idp_registration": {preset: _registration(preset, request) for preset in sso_presets.PRESETS},
        }
    return {
        "configured": True,
        "enabled": cfg["enabled"],
        "preset": cfg["preset"],
        "provider_type": cfg["provider_type"],
        "tenant_id": cfg["tenant_id"],
        "issuer": cfg["issuer"],
        "client_id": cfg["client_id"],
        "display_name": cfg["display_name"],
        "allowed_email_domains": cfg["allowed_email_domains"],
        "has_client_secret": cfg["has_client_secret"],
        "vault_key_configured": vault_key_configured(),
        "updated_at": cfg["updated_at"],
        "updated_by": cfg["updated_by"],
        "idp_registration": {preset: _registration(preset, request) for preset in sso_presets.PRESETS},
    }


@router.get("/config", response_model=SsoConfigStatus)
async def get_sso_config(request: Request, user: dict = Depends(require_admin)):
    """Config status for the admin panel. Never returns the secret.

    ``idp_registration`` lists, per preset, what the identity provider's
    admin must register for this instance: redirect URI, app type, scopes and
    the claims the sign-in reads."""
    return _config_response(request)


@router.put("/config", response_model=SsoConfigStatus)
def put_sso_config(body: SsoConfigBody, request: Request, user: dict = Depends(require_super_admin)):
    """Upsert the singleton config. ``entra`` validates ``tenant_id`` via the
    imported single-tenant validator; ``okta`` and ``generic`` validate
    ``issuer`` as an absolute https URL with no query or fragment.
    ``enabled=true`` additionally requires a stored, decryptable secret (and
    the always-required non-empty domain list)."""
    from src.repositories.sso_config_pg import normalize_domains

    problem = sso_presets.preset_error(body.preset) or _locator_problem(body)
    if problem:
        raise HTTPException(status_code=422, detail=problem)
    if sso_presets.uses_issuer(body.preset):
        problem = sso_presets.destination_error(body.issuer)
        if problem:
            raise HTTPException(status_code=422, detail=problem)
    if not body.client_id.strip():
        raise HTTPException(status_code=422, detail="client_id must not be empty")
    if not body.display_name.strip():
        raise HTTPException(status_code=422, detail="display_name must not be empty")
    domains = normalize_domains(body.allowed_email_domains)
    if not domains:
        raise HTTPException(
            status_code=422,
            detail=(
                "allowed_email_domains must name at least one domain — the allowlist is "
                "the boundary on whose identities the external tenant may assert, and it "
                "is deliberately NOT inherited from auth.allowed_domain"
            ),
        )

    repo = sso_config_repo()
    prev = repo.get_config()
    if body.enabled and repo.get_client_secret() is None:
        raise HTTPException(
            status_code=422,
            detail=(
                "enable_requires_secret: store a decryptable client secret "
                "(PUT /api/admin/sso/client-secret) before enabling the provider"
            ),
        )
    was_enabled = bool(prev and prev["enabled"])
    if was_enabled and not body.enabled:
        _refuse_if_last_login_door("disabling SSO sign-in")

    repo.upsert_config(
        preset=body.preset,
        tenant_id=body.tenant_id,
        issuer=body.issuer,
        client_id=body.client_id.strip(),
        display_name=body.display_name.strip(),
        allowed_email_domains=domains,
        enabled=body.enabled,
        updated_by=user["id"],
    )
    _audit(user["id"], "sso.config.set", "sso_config:default")
    if body.enabled and not was_enabled:
        _audit(user["id"], "sso.config.enable", "sso_config:default")
    elif was_enabled and not body.enabled:
        _audit(user["id"], "sso.config.disable", "sso_config:default")
    return _config_response(request)


@router.put("/client-secret", status_code=204)
def set_sso_client_secret(body: SsoSecretBody, user: dict = Depends(require_super_admin)):
    """Store (or rotate) the client secret. Write-only."""
    if not body.value:
        raise HTTPException(status_code=400, detail="secret value required")
    try:
        stored = sso_config_repo().set_client_secret(body.value)
    except VaultKeyNotConfiguredError as exc:
        raise HTTPException(
            status_code=409,
            detail="vault_key_not_configured: set AGNES_VAULT_KEY on the server before storing secrets",
        ) from exc
    if not stored:
        raise HTTPException(status_code=404, detail="sso_not_configured: save the SSO config first")
    _audit(user["id"], "sso.secret.set", "sso_config:default")


@router.delete("/client-secret", status_code=204)
def clear_sso_client_secret(user: dict = Depends(require_super_admin)):
    """Clear the stored secret (the provider becomes unavailable)."""
    _refuse_if_last_login_door("clearing the SSO client secret")
    if not sso_config_repo().clear_client_secret():
        raise HTTPException(status_code=404, detail="sso_not_configured")
    _audit(user["id"], "sso.secret.delete", "sso_config:default")


@router.delete("/config", status_code=204)
def delete_sso_config(user: dict = Depends(require_super_admin)):
    """Delete the config row + secret. KEEPS ``user_external_identities``
    rows — they are historically true links, inert unless the same tenant is
    configured again; purgeable per-user via the identities endpoint."""
    _refuse_if_last_login_door("deleting the SSO config")
    if not sso_config_repo().delete_config():
        raise HTTPException(status_code=404, detail="sso_not_configured")
    _audit(user["id"], "sso.config.delete", "sso_config:default")


def _fetch_discovery_document(url: str, private_networks: str = "refuse") -> dict:
    """GET the OIDC discovery document. Isolated for tests to monkeypatch."""
    from src.net.ssrf_safe_client import build_client

    with build_client(timeout=_DISCOVERY_TIMEOUT_SECONDS, https_only=True, private_networks=private_networks) as http:
        resp = http.get(url)
    resp.raise_for_status()
    return resp.json()


def _stored_locator_problem(cfg: dict) -> str | None:
    if sso_presets.uses_issuer(cfg["preset"]):
        problem = sso_presets.issuer_error(cfg["issuer"])
        return f"issuer invalid: {problem}" if problem else None
    problem = _tenant_problem(cfg["tenant_id"] or "")
    return f"tenant_id invalid: {problem}" if problem else None


@router.post("/test-config", response_model=SsoTestConfigResult, response_model_exclude_unset=True)
async def test_sso_config(user: dict = Depends(require_admin)):
    """Server-side reachability probe: locator validation, secret presence +
    decryptability, then the provider's OIDC discovery document. For an
    issuer-located preset the document's ``issuer`` must equal the configured
    one, which is what the ID token's ``iss`` is later checked against. The
    Entra URL is a fixed host with the tenant quoted into a single path
    segment (the ``microsoft.py`` discovery-URL pattern); an issuer URL has
    been validated as absolute https with no query or fragment."""
    repo = sso_config_repo()
    cfg = repo.get_config()
    if cfg is None:
        raise HTTPException(status_code=404, detail="sso_not_configured")

    problem = _stored_locator_problem(cfg)
    if problem:
        return {"ok": False, "error": problem}
    if not cfg["allowed_email_domains"]:
        return {"ok": False, "error": "allowed_email_domains is empty — the callback would fail closed"}
    if repo.get_client_secret() is None:
        return {"ok": False, "error": "client secret is missing or no longer decrypts — (re-)set it first"}

    from starlette.concurrency import run_in_threadpool

    issuer_located = sso_presets.uses_issuer(cfg["preset"])
    if issuer_located:
        problem = await run_in_threadpool(sso_presets.destination_error, cfg["issuer"])
        if problem:
            return {"ok": False, "preset": cfg["preset"], "error": problem}

    url = sso_presets.discovery_url(cfg)
    mode = sso_presets.private_networks_mode(cfg["issuer"]) if issuer_located else "refuse"
    try:
        # Blocking httpx call (up to the 10s timeout) — off the event loop.
        doc = await run_in_threadpool(_fetch_discovery_document, url, private_networks=mode)
    except Exception as exc:
        # %r + slice: the response body/exception text originates from the
        # network — same logging discipline as the OAuth callbacks.
        logger.warning("SSO test-config discovery fetch failed: %r", str(exc)[:500])
        return {"ok": False, "error": f"discovery fetch failed: {str(exc)[:200]}"}

    published = sso_presets.normalize_issuer(str(_text(doc.get("issuer")) or ""))
    expected = sso_presets.normalize_issuer(cfg["issuer"])
    if issuer_located and published != expected:
        return {
            "ok": False,
            "preset": cfg["preset"],
            "error": (
                f"issuer mismatch: the discovery document names {published or '(none)'!r}, "
                f"the config says {expected!r} — enter the issuer exactly as the provider publishes it"
            ),
        }
    problem = sso_presets.metadata_error(doc, cfg)
    if problem:
        return {"ok": False, "preset": cfg["preset"], "error": f"discovery document refused: {problem}"}
    return {
        "ok": True,
        "preset": cfg["preset"],
        "issuer": _text(doc.get("issuer")),
        "authorization_endpoint": _text(doc.get("authorization_endpoint")),
        "token_endpoint": _text(doc.get("token_endpoint")),
    }


class SsoTestResult(BaseModel):
    error: str | None = None
    email: str = ""
    subject: str = ""
    realm: str = ""
    preset: str
    preset_label: str
    subject_claim: str
    realm_claim: str
    domain: str = ""
    domain_allowed: bool = False
    allowed_domains: list[str] = Field(default_factory=list)
    display_name: str = ""
    binding_outcome: str | None = None
    binding_refusal: str | None = None
    binding_account_email: str | None = None
    binding_rename_refusal: str | None = None


@router.get("/test-result", response_model=SsoTestResult)
async def get_sso_test_result(request: Request, user: dict = Depends(require_admin)):
    """The result of the test sign-in this browser session ran last
    (``/auth/sso/login?mode=test``); 404 when it ran none."""
    from app.auth.providers.sso import TEST_RESULT_SESSION_KEY

    result = request.session.get(TEST_RESULT_SESSION_KEY)
    if not isinstance(result, dict) or result.get("admin_id") != user["id"]:
        raise HTTPException(status_code=404, detail="No SSO test sign-in result in this session.")
    return result


@router.get("/identities")
async def list_sso_identities(
    limit: int = Query(default=_IDENTITIES_PAGE_DEFAULT, ge=1),
    offset: int = Query(default=0, ge=0, le=MAX_OFFSET),
    user: dict = Depends(require_admin),
):
    """Paginated list of linked external identities, newest link first."""
    limit = min(limit, _IDENTITIES_PAGE_MAX)
    repo = user_external_identities_repo()
    rows = repo.list_page(limit=limit, offset=offset)
    return {
        "identities": [
            {
                "user_id": r["user_id"],
                "email": r["email"],
                "email_at_link": r["email_at_link"],
                "provider_type": r["provider_type"],
                "tenant_id": r["tenant_id"],
                "subject": r["subject"],
                "linked_at": r["linked_at"],
                "last_login_at": r["last_login_at"],
            }
            for r in rows
        ],
        "total": repo.count(),
        "limit": limit,
        "offset": offset,
    }


@router.delete("/identities/{user_id}", status_code=204)
def unlink_sso_identity(user_id: str, user: dict = Depends(require_super_admin)):
    """Admin unlink — hard delete of the identity row; the recovery tool for
    a mis-attach. Does not touch the user row itself."""
    from app.auth.super_admin import guard_listed_email
    from src.repositories import users_repo

    guard_listed_email((users_repo().get_by_id(user_id) or {}).get("email") or "", user)
    if not user_external_identities_repo().unlink(user_id):
        raise HTTPException(status_code=404, detail="identity_not_found")
    from src.repositories import sharepoint_memberships_repo
    from src.sharepoint_access.readability_cache import publish_invalidation

    sharepoint_memberships_repo().drop_user_snapshot(user_id)
    publish_invalidation()
    _audit(user["id"], "sso.identity.unlinked", f"user:{user_id}")
