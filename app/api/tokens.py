"""Personal access token endpoints (#12)."""

import hashlib
import logging
import uuid
from datetime import datetime, timezone, timedelta
from collections.abc import Callable, Sequence
from typing import Optional, List

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.auth.access import require_admin
from app.auth.dependencies import (
    require_session_token,
    require_person_credential,
    get_current_user,
    request_credential_lineage_claims,
    _get_db,
)
from app.auth.jwt import create_access_token
from app.auth.pat_resolver import TELEMETRY_SCOPE, TOKEN_SCOPES_CLAIM
from app.auth.super_admin import guard_protected_account
from app.cursor import MAX_OFFSET

from src.audit_helpers import log_safe
from src.plain_text import is_plain_text, to_plain_text
from src.repositories import (
    access_token_repo,
    client_sessions_repo,
    audit_repo,
)

logger = logging.getLogger(__name__)

MAX_PAT_TTL_DAYS = 365
DEFAULT_PAT_TTL_DAYS = 90
_MAX_PAT_TTL_SECONDS = MAX_PAT_TTL_DAYS * 86400
SELF_SERVICE_SCOPES = frozenset({"general", "bootstrap-analyst"})
TOKEN_NAME_MAX_LENGTH = 200

router = APIRouter(prefix="/auth/tokens", tags=["tokens"])
admin_router = APIRouter(prefix="/auth/admin/tokens", tags=["tokens-admin"])


class CreateTokenRequest(BaseModel):
    name: str
    expires_in_days: Optional[int] = DEFAULT_PAT_TTL_DAYS
    # Informational tag carried in the JWT (`scope` claim) and the audit log.
    # The special value "bootstrap-analyst" force-clamps the resolved TTL to
    # at most 1 hour regardless of the requested lifetime, so the bootstrap
    # PAT can't be repurposed as a long-lived credential.
    scope: str = "general"
    # If set, wins over expires_in_days. Same one-year cap.
    ttl_seconds: Optional[int] = None
    # v106: credential data-read surface — 'all' (default here: self-service
    # PATs back CI/automation, so no silent narrowing on upgrade) or 'stack'
    # (catalog/query follow the owner's stack even for admins; the value is
    # inert for non-admins, whose read surface is stack-scoped regardless).
    surface: str = "all"
    scopes: list[str] | None = Field(
        default=None,
        description=(
            "Token scopes: the routes the token may call, never wider than its account's grants (`read:data`). "
            "Only a service account's token takes them; on `POST /auth/tokens` any "
            "scope answers `422 token_scopes_service_accounts_only`."
        ),
    )

    @field_validator("name")
    @classmethod
    def _bounded_plain_name(cls, value: str) -> str:
        if len(value.strip()) > TOKEN_NAME_MAX_LENGTH:
            raise ValueError(f"name must be at most {TOKEN_NAME_MAX_LENGTH} characters")
        if not is_plain_text(value.strip()):
            raise ValueError("name must be plain text (no line breaks, control or invisible formatting characters)")
        return value


def server_token_name(text: str) -> str:
    return " ".join(to_plain_text(text).split())[:TOKEN_NAME_MAX_LENGTH].strip()


MAX_ACTIVE_TELEMETRY_TOKENS = 20
TELEMETRY_NAME_PREFIX = "telemetry \u00b7 "


_TOKEN_LIFETIME_FIELDS = ("expires_in_days", "ttl_seconds")


class CreateTelemetryTokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    device: str = Field(min_length=1, max_length=60, pattern=r"^[ -~]+$")

    @model_validator(mode="before")
    @classmethod
    def _refuse_a_lifetime(cls, data):
        if isinstance(data, dict):
            asked = [field for field in _TOKEN_LIFETIME_FIELDS if field in data]
            if asked:
                raise ValueError(
                    f"A telemetry token takes device only, not {' or '.join(asked)}; it does not expire "
                    "and ends when revoked (DELETE /auth/tokens/{token_id} or the token page)"
                )
        return data

    @field_validator("device", mode="before")
    @classmethod
    def _strip_device(cls, value):
        return value.strip() if isinstance(value, str) else value


class CreateTokenResponse(BaseModel):
    id: str
    name: str
    prefix: str
    token: str  # raw token — returned exactly once
    expires_at: Optional[str]
    created_at: str
    scopes: list[str] = Field(default_factory=list, description="The token scopes; empty when the token has none.")


class TokenListItem(BaseModel):
    id: str
    name: str
    prefix: str
    created_at: str
    expires_at: Optional[str]
    last_used_at: Optional[str]
    revoked_at: Optional[str]
    # v106: 'all' | 'stack' — lets owners/admins audit which tokens still
    # carry the full (god-mode-capable) read surface.
    surface: Optional[str] = "all"


class AdminTokenItem(TokenListItem):
    """Admin list row: adds owner identity + last IP for incident response."""

    user_id: str
    user_email: Optional[str] = None
    last_used_ip: Optional[str] = None


def _audit(conn, actor: str, action: str, target: str, params=None):
    try:
        audit_repo().log(user_id=actor, action=action, resource=f"token:{target}", params=params)
    except Exception:
        pass


def _row_to_item(row: dict) -> TokenListItem:
    return TokenListItem(
        id=row["id"],
        name=row["name"],
        prefix=row["prefix"],
        created_at=str(row.get("created_at") or ""),
        expires_at=str(row["expires_at"]) if row.get("expires_at") else None,
        last_used_at=str(row["last_used_at"]) if row.get("last_used_at") else None,
        revoked_at=str(row["revoked_at"]) if row.get("revoked_at") else None,
        surface=row.get("surface") or "all",
    )


def _row_to_admin_item(row: dict) -> AdminTokenItem:
    return AdminTokenItem(
        id=row["id"],
        name=row["name"],
        prefix=row["prefix"],
        created_at=str(row.get("created_at") or ""),
        expires_at=str(row["expires_at"]) if row.get("expires_at") else None,
        last_used_at=str(row["last_used_at"]) if row.get("last_used_at") else None,
        revoked_at=str(row["revoked_at"]) if row.get("revoked_at") else None,
        user_id=row.get("user_id") or "",
        user_email=row.get("user_email"),
        last_used_ip=row.get("last_used_ip"),
        surface=row.get("surface") or "all",
    )


def mint_pat(
    user_id: str,
    email: str,
    payload: CreateTokenRequest,
    *,
    store: Callable[..., None] | None = None,
    lineage: dict | None = None,
    scopes: Sequence[str] = (),
) -> CreateTokenResponse:
    """The one PAT-creation pipeline (validation → JWT mint → DB row).

    Shared by ``create_token`` (an interactive caller minting their OWN
    token) and ``app.api.admin_service_accounts`` (an admin minting a token
    FOR a service account, issue #1534) — the identity a token authenticates
    as is just ``user_id``/``email``, so the same function covers both
    without a second token pipeline. Callers are responsible for their own
    authorization gate and audit call; this function only mints.
    """
    if not payload.name.strip():
        raise HTTPException(status_code=400, detail="name is required")
    if payload.surface not in ("all", "stack"):
        raise HTTPException(status_code=400, detail="surface must be 'all' or 'stack'")
    if payload.expires_in_days is None and payload.ttl_seconds is None and payload.scope != TELEMETRY_SCOPE:
        raise HTTPException(
            status_code=400,
            detail=f"A token must expire: set expires_in_days (at most {MAX_PAT_TTL_DAYS})",
        )
    if payload.expires_in_days is not None and payload.expires_in_days <= 0:
        raise HTTPException(status_code=400, detail="expires_in_days must be a positive integer")
    if (
        payload.ttl_seconds is None
        and payload.expires_in_days is not None
        and payload.expires_in_days > MAX_PAT_TTL_DAYS
    ):
        raise HTTPException(status_code=400, detail=f"expires_in_days must not exceed {MAX_PAT_TTL_DAYS} (1 year)")
    if payload.ttl_seconds is not None and payload.ttl_seconds <= 0:
        raise HTTPException(status_code=400, detail="ttl_seconds must be a positive integer")
    if payload.ttl_seconds is not None and payload.ttl_seconds > _MAX_PAT_TTL_SECONDS:
        raise HTTPException(
            status_code=400,
            detail=f"ttl_seconds must not exceed {_MAX_PAT_TTL_SECONDS} ({MAX_PAT_TTL_DAYS} days)",
        )

    never_expires = payload.scope == TELEMETRY_SCOPE and payload.expires_in_days is None and payload.ttl_seconds is None
    if never_expires:
        expires_delta = timedelta(0)
    elif payload.ttl_seconds is not None:
        expires_delta = timedelta(seconds=payload.ttl_seconds)
    else:
        expires_delta = timedelta(days=payload.expires_in_days)

    # Force-clamp bootstrap-analyst PATs to <= 1 h regardless of request, so
    # an init-time PAT can't be repurposed as a long-lived credential.
    if payload.scope == "bootstrap-analyst":
        expires_delta = min(expires_delta, timedelta(hours=1))

    expires_at = None if never_expires else datetime.now(timezone.utc) + expires_delta

    repo = access_token_repo()
    token_id = str(uuid.uuid4())
    claims: dict[str, object] = {"scope": payload.scope, **(lineage or {})}
    if scopes:
        claims[TOKEN_SCOPES_CLAIM] = list(scopes)
    # Build the JWT that embeds jti=token_id and typ=pat
    jwt_token = create_access_token(
        user_id=user_id,
        email=email,
        token_id=token_id,
        typ="pat",
        expires_delta=expires_delta,
        omit_exp=never_expires,
        extra_claims=claims,
    )
    # Prefix: first 8 chars of the jti (UUID) — uniquely identifies the token in UI
    # without exposing JWT headers (which all start with "eyJhbGci…" and are useless
    # for identification). The JWT itself is returned ONCE in the response body.
    prefix = token_id.replace("-", "")[:8]
    # token_hash = sha256(raw JWT). Used in verify_token as defense-in-depth.
    token_hash = hashlib.sha256(jwt_token.encode()).hexdigest()
    row: dict[str, object] = {
        "id": token_id,
        "user_id": user_id,
        "name": payload.name.strip(),
        "token_hash": token_hash,
        "prefix": prefix,
        "expires_at": expires_at,
        "surface": payload.surface,
        "scopes": payload.scope,
    }
    if scopes:
        row["token_scopes"] = list(scopes)
    (store or repo.create)(**row)
    return CreateTokenResponse(
        id=token_id,
        name=payload.name.strip(),
        prefix=prefix,
        token=jwt_token,  # returned EXACTLY ONCE; never retrievable again
        expires_at=None if expires_at is None else str(expires_at),
        created_at=str(datetime.now(timezone.utc)),
        scopes=list(scopes),
    )


@router.post("", response_model=CreateTokenResponse, status_code=201)
async def create_token(
    payload: CreateTokenRequest,
    user: dict = Depends(require_session_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    if payload.scope not in SELF_SERVICE_SCOPES:
        raise HTTPException(
            status_code=400,
            detail=(
                "scope must be 'general' or 'bootstrap-analyst'; a telemetry token is issued only by "
                "POST /auth/tokens/telemetry (agnes telemetry enable)"
            ),
        )
    if payload.scopes:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "token_scopes_service_accounts_only",
                "message": "Token scopes are set only on a service account's token: "
                "POST /api/admin/service-accounts/{service_account_id}/tokens.",
            },
        )
    result = mint_pat(user["id"], user["email"], payload)
    _audit(
        conn,
        user["id"],
        "token.create",
        result.id,
        {"name": payload.name, "scope": payload.scope, "surface": payload.surface},
    )
    return result


def _require_session_store(user: dict = Depends(get_current_user)) -> None:
    client_sessions_repo()


@router.post(
    "/telemetry",
    response_model=CreateTokenResponse,
    status_code=201,
    dependencies=[Depends(_require_session_store)],
)
def create_telemetry_token(
    payload: CreateTelemetryTokenRequest,
    request: Request,
    user: dict = Depends(require_person_credential),
):
    name = f"{TELEMETRY_NAME_PREFIX}{payload.device}"
    replaced = 0

    def _store_replacing_device_token(**row) -> None:
        nonlocal replaced
        count = access_token_repo().create_replacing_device_token(cap=MAX_ACTIVE_TELEMETRY_TOKENS, **row)
        if count is None:
            raise HTTPException(
                status_code=409,
                detail="too many active telemetry tokens; revoke unused ones with agnes auth token revoke or the token page",
            )
        replaced = count

    result = mint_pat(
        user["id"],
        user["email"],
        CreateTokenRequest(name=name, scope=TELEMETRY_SCOPE, expires_in_days=None),
        store=_store_replacing_device_token,
        lineage=request_credential_lineage_claims(request),
    )
    log_safe(
        user_id=user["id"],
        action="token.create",
        resource=f"token:{result.id}",
        params={"name": name, "scope": TELEMETRY_SCOPE, "replaced": replaced},
    )
    return result


@router.get("", response_model=List[TokenListItem])
async def list_tokens(
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    # PATs may list their owner's own tokens — required by the documented
    # `agnes auth token list` CLI flow (HEADLESS_USAGE.md). Only `create_token`
    # is session-only (to block PAT-spawning-PAT chains).
    rows = access_token_repo().list_for_user(user["id"])
    log_safe(user_id=user["id"], action="token.list", resource="token:own", params={"scope": "own"})
    return [_row_to_item(r) for r in rows]


@router.get("/{token_id}", response_model=TokenListItem)
async def get_token(
    token_id: str,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    row = access_token_repo().get_by_id(token_id)
    if not row or row["user_id"] != user["id"]:
        raise HTTPException(status_code=404, detail="Token not found")
    log_safe(user_id=user["id"], action="token.list", resource=f"token:{token_id}", params={"scope": "one"})
    return _row_to_item(row)


def disable_push_devices(token_id: str, reason: str) -> None:
    from src.repositories import RequiresPostgresBackend, push_devices_repo

    try:
        push_devices_repo().disable_for_token(token_id, reason)
    except RequiresPostgresBackend:
        return
    except Exception:
        logger.exception("could not disable push devices bound to revoked token %s", token_id)


@router.delete("/{token_id}", status_code=204)
async def revoke_token(
    token_id: str,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    repo = access_token_repo()
    row = repo.get_by_id(token_id)
    if not row or row["user_id"] != user["id"]:
        raise HTTPException(status_code=404, detail="Token not found")
    repo.revoke(token_id)
    disable_push_devices(token_id, "token_revoked")
    _audit(conn, user["id"], "token.revoke", token_id)


# Admin — list & revoke tokens across users (for incident response)


@admin_router.get("", response_model=List[AdminTokenItem])
async def admin_list_tokens(
    limit: int = Query(default=1000, ge=1, le=10000),
    offset: int = Query(default=0, ge=0, le=MAX_OFFSET),
    user_id: Optional[str] = Query(default=None, min_length=1, max_length=256),
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    rows = access_token_repo().list_all_with_user(limit=limit, offset=offset, user_id=user_id)
    if user_id is None:
        log_safe(user_id=user["id"], action="token.list", resource="token:admin_all", params={"scope": "admin_all"})
    else:
        log_safe(
            user_id=user["id"],
            action="token.list",
            resource=f"user:{user_id}",
            params={"scope": "admin_user", "owner_id": user_id},
        )
    return [_row_to_admin_item(r) for r in rows]


@admin_router.delete("/{token_id}", status_code=204)
async def admin_revoke_token(
    token_id: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    repo = access_token_repo()
    row = repo.get_by_id(token_id)
    if not row:
        raise HTTPException(status_code=404, detail="Token not found")
    guard_protected_account(row["user_id"], user, conn)
    repo.revoke(token_id)
    disable_push_devices(token_id, "token_revoked_by_admin")
    _audit(conn, user["id"], "token.admin_revoke", token_id, {"owner_id": row["user_id"]})
