import base64
import hashlib
import json
import re
import secrets
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode, urlsplit

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.api._plain_name import server_plain_name
from app.auth.access import require_admin
from app.auth.dependencies import _get_db, require_person_credential, require_session_token
from app.auth.jwt import create_access_token
from app.auth.pat_resolver import ANCESTOR_TOKEN_IDS_CLAIM, lineage_claims
from app.coordination.factory import coordination, resolve_backend_name
from app.instance_config import get_public_url, get_value
from cli.elevation import MAX_ELEVATION_MINUTES, MIN_ELEVATION_MINUTES
from src.audit_helpers import log_safe
from src.repositories import access_token_repo
from src.repositories.cli_auth_codes import CliAuthCodeRepository

router = APIRouter(prefix="/cli/auth", tags=["cli-auth"])

# Exchange-code lifetime. Long enough to cover a Google sign-in detour, short
# enough that a leaked code in browser history is useless.
_CODE_TTL = timedelta(seconds=120)
# Default lifetime of the PAT minted by this flow. Mirrors the CLI token
# default (90d) so analysts re-auth quarterly, not weekly.
_PAT_TTL_DAYS = 90
DEFAULT_MAX_RESCOPE_ANCESTORS = 8
MAX_RESCOPE_ANCESTORS_CEILING = 32

# Coordination-backend KV key prefix for CLI-auth codes (redis mode only —
# see _create_cli_auth_code / _consume_cli_auth_code below).
_CLI_AUTH_KV_PREFIX = "cli-auth:"

_PKCE_KEY_PREFIX = "pkce-s256:"
_ELEVATION_KEY_PREFIX = "elevate-s256:"
ELEVATION_MODES = ("browser", "self", "off")
DEFAULT_ELEVATION_MODE = "browser"
_RAW_CODE_RE = re.compile(r"[A-Za-z0-9_-]{43}")
_CHALLENGE_RE = re.compile(r"[A-Za-z0-9_-]{43}")
_VERIFIER_RE = re.compile(r"[A-Za-z0-9._~-]{43,128}")
_DEFAULT_PORTS = {"http": 80, "https": 443}

IOS_REDIRECT = "ios"
IOS_REDIRECT_URI = "com.keboola.agnes.ios:/auth/callback"


def _plain_code_key(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def _pkce_code_key(challenge: str, code: str) -> str:
    return _PKCE_KEY_PREFIX + hashlib.sha256(f"{challenge}:{code}".encode()).hexdigest()


def _elevation_code_key(challenge: str, code: str, minutes: int) -> str:
    return _ELEVATION_KEY_PREFIX + hashlib.sha256(f"{challenge}:{code}:{minutes}".encode()).hexdigest()


def elevation_mode() -> str:
    raw = get_value("auth", "cli_elevation", default=DEFAULT_ELEVATION_MODE)
    if raw is False:
        return "off"
    return raw if raw in ELEVATION_MODES else DEFAULT_ELEVATION_MODE


def max_elevation_minutes() -> int:
    raw = get_value("auth", "cli_elevation_max_minutes", default=MAX_ELEVATION_MINUTES)
    if isinstance(raw, bool):
        return MAX_ELEVATION_MINUTES
    try:
        limit = int(raw)
    except (TypeError, ValueError, OverflowError):
        return MAX_ELEVATION_MINUTES
    return min(max(limit, MIN_ELEVATION_MINUTES), MAX_ELEVATION_MINUTES)


def _elevation_refusal(code: str, message: str) -> HTTPException:
    return HTTPException(status_code=403, detail={"code": code, "message": message})


def _check_elevation_allowed(minutes: int | None) -> str:
    mode = elevation_mode()
    if mode == "off":
        raise _elevation_refusal(
            "elevation_disabled",
            "Admin elevation from the CLI is turned off on this server. Use a browser session for admin work.",
        )
    limit = max_elevation_minutes()
    if minutes is not None and minutes > limit:
        raise _elevation_refusal(
            "elevation_too_long",
            f"This server allows an elevation of at most {limit} minutes. Ask for {limit} or fewer.",
        )
    return mode


def _challenge_for_verifier(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _canonical_origin(raw: str) -> str:
    parts = urlsplit(raw.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if ":" in host:
        host = f"[{host}]"
    port = parts.port
    netloc = host if port is None or port == _DEFAULT_PORTS.get(scheme) else f"{host}:{port}"
    return f"{scheme}://{netloc}{parts.path.rstrip('/')}"


def _issuer(request: Request) -> str:
    configured = get_public_url()
    return _canonical_origin(configured or str(request.base_url))


@contextmanager
def _cli_auth_repo(conn):
    """Yield the cli-auth-codes repo bound to the right DuckDB handle.

    ``cli_auth_codes`` is a DuckDB-local operational table (single-use CLI-login
    exchange codes, ~2-min TTL) with no Postgres mirror. On Postgres the request
    ``conn`` (from ``_get_db``) is None — the system DuckDB must never be opened
    there — so fall back to the dedicated ``operational.duckdb`` file, which the
    same in-process ``confirm()`` (``POST /cli/auth/start``) and ``exchange()``
    (``POST /cli/auth/exchange``) handlers share. On DuckDB the caller's
    system-DB conn is used as-is.

    The operational cursor opened here is CLOSED on exit — it has no ``_get_db``
    generator ``finally`` to release it, so a plain return would leak one cursor
    per request on Postgres. A caller-supplied DuckDB conn is left untouched for
    its own owner to close.

    Only used by the ``memory`` coordination backend path (the zero-config
    default) — see ``_create_cli_auth_code`` / ``_consume_cli_auth_code``
    below, which route to ``coordination()`` KV instead when
    ``coordination.backend=redis``.
    """
    if conn is not None:
        yield CliAuthCodeRepository(conn)
        return
    from src.db import get_operational_db

    owned = get_operational_db()
    try:
        yield CliAuthCodeRepository(owned)
    finally:
        owned.close()


def _create_cli_auth_code(conn, code_hash: str, user_id: str, email: str, ttl: timedelta | None = None) -> None:
    """Persist a freshly minted CLI-auth code.

    Storage strategy for this site: ``coordination.backend=redis`` writes the
    code straight to the coordination KV (prefix ``cli-auth:``, TTL =
    ``ttl``) and never touches DuckDB. The zero-config ``memory``
    backend (default) keeps today's ``cli_auth_codes`` DuckDB path unchanged
    (system db on DuckDB-state instances, the dedicated ``operational.duckdb``
    fallback on Postgres-state instances — see ``_cli_auth_repo``).

    ``ttl`` defaults to ``_CODE_TTL`` (the ~2-minute browser-loopback
    window) but callers minting a different flavor of code through this
    SAME single-use store — e.g. ``POST /api/me/setup-code``'s 15-minute
    "paste into your agent" code — pass their own lifetime. The store
    itself (``cli_auth_codes`` / the redis KV) is TTL-per-entry, not
    fixed, so this is just plumbing the caller's choice through.

    FLUSHALL story: a code lost mid-flight (coordination backend loses state
    between mint and exchange) just fails that one exchange attempt — the
    caller re-runs the mint step. Acceptable for a short-TTL, single-use code.
    """
    if ttl is None:
        ttl = _CODE_TTL  # resolved at call time so a patched _CODE_TTL is honoured
    if resolve_backend_name() == "redis":
        coordination().kv_set(
            f"{_CLI_AUTH_KV_PREFIX}{code_hash}",
            json.dumps({"user_id": user_id, "email": email}),
            ttl_s=int(ttl.total_seconds()),
        )
        return
    with _cli_auth_repo(conn) as _repo:
        _repo.create(
            code_hash=code_hash,
            user_id=user_id,
            email=email,
            expires_at=datetime.now(UTC) + ttl,
        )


def _consume_cli_auth_code(conn, code_hash: str) -> dict[str, Any] | None:
    """Atomically claim a CLI-auth code exactly once.

    Mirrors ``_create_cli_auth_code``'s backend strategy: redis mode does an
    atomic KV get-and-delete (single-use by construction, and the KV's own
    TTL means an expired code is simply absent — no separate expiry check
    needed); memory mode falls through to the existing DuckDB
    ``UPDATE ... RETURNING`` repo path.
    """
    if resolve_backend_name() == "redis":
        raw = coordination().kv_delete(f"{_CLI_AUTH_KV_PREFIX}{code_hash}")
        if raw is None:
            return None
        try:
            rec = json.loads(raw)
            return {"user_id": rec["user_id"], "email": rec["email"]}
        except (ValueError, KeyError, TypeError):
            return None
    with _cli_auth_repo(conn) as _repo:
        return _repo.consume(code_hash)


def _validate_loopback(port: int, state: str) -> None:
    """Reject anything that isn't a plausible loopback callback request.

    ``port`` must be a non-privileged TCP port; ``state`` must be a non-trivial
    opaque token. The redirect host is always hard-coded to 127.0.0.1, so there
    is no open-redirect surface — only the port is caller-supplied.
    """
    if port < 1024 or port > 65535:
        raise HTTPException(status_code=400, detail="invalid loopback port")
    _validate_state(state)


def _validate_state(state: str) -> None:
    if not state or len(state) < 16 or len(state) > 256 or not state.isascii():
        raise HTTPException(status_code=400, detail="invalid state")


def _validate_destination(port: int | None, redirect: str | None, state: str) -> str:
    if port is not None and redirect is not None:
        raise HTTPException(status_code=400, detail="exactly one of port or redirect is required")
    if redirect is not None:
        if redirect != IOS_REDIRECT:
            raise HTTPException(status_code=400, detail="invalid redirect")
        _validate_state(state)
        return IOS_REDIRECT_URI
    if port is None:
        raise HTTPException(status_code=400, detail="exactly one of port or redirect is required")
    _validate_loopback(port, state)
    return f"http://127.0.0.1:{port}/callback"


class AuthorizeLoopbackRequest(BaseModel):
    port: int | None = None
    redirect: str | None = None
    state: str
    code_challenge: str | None = None
    code_challenge_method: str | None = None
    elevate_minutes: int | None = Field(default=None, ge=MIN_ELEVATION_MINUTES, le=MAX_ELEVATION_MINUTES)


class AuthorizeLoopbackResponse(BaseModel):
    redirect_url: str


@router.post("/start", response_model=AuthorizeLoopbackResponse)
def confirm(
    payload: AuthorizeLoopbackRequest,
    request: Request,
    user: dict = Depends(require_session_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> AuthorizeLoopbackResponse:
    """Mint a single-use code bound to a PKCE challenge and return the callback URL that carries it.

    Exactly one of ``port`` (CLI loopback on 127.0.0.1) or ``redirect=ios``
    (the Agnes iPhone app's registered URL scheme) selects the destination.
    """
    callback = _validate_destination(payload.port, payload.redirect, payload.state)
    challenge = payload.code_challenge
    if payload.code_challenge_method != "S256" or not challenge or not _CHALLENGE_RE.fullmatch(challenge):
        raise HTTPException(status_code=400, detail="a PKCE S256 code_challenge is required")

    raw_code = secrets.token_urlsafe(32)
    minutes = payload.elevate_minutes
    if minutes is not None:
        if payload.port is None:
            raise HTTPException(status_code=400, detail="an elevation is confirmed only for the CLI")
        require_admin(user=user, conn=conn)
        _check_elevation_allowed(minutes)
        code_key = _elevation_code_key(challenge, raw_code, minutes)
    else:
        code_key = _pkce_code_key(challenge, raw_code)
    _create_cli_auth_code(conn, code_key, user["id"], user["email"])
    log_safe(
        user_id=user["id"],
        action="cli_auth.code_issued",
        resource="cli_auth",
        params={"port": payload.port, "redirect": payload.redirect, "pkce": True, "elevate_minutes": minutes},
    )
    query = urlencode({"code": raw_code, "state": payload.state, "iss": _issuer(request)})
    return AuthorizeLoopbackResponse(redirect_url=f"{callback}?{query}")


class ExchangeRequest(BaseModel):
    code: str
    name: str | None = None
    code_verifier: str | None = None


class ExchangeResponse(BaseModel):
    token: str
    email: str
    expires_at: str | None
    token_id: str


@router.post("/exchange", response_model=ExchangeResponse)
async def exchange(
    payload: ExchangeRequest,
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Trade a single-use code for a real Personal Access Token.

    No session required — the code itself is the bearer of authority, and it
    was minted only after an authenticated browser confirmation. A browser
    login code is redeemable only together with the PKCE ``code_verifier``
    whose S256 challenge it was minted for; a setup code is redeemable only
    without one.
    """
    if not payload.code:
        raise HTTPException(status_code=400, detail="code is required")
    if not _RAW_CODE_RE.fullmatch(payload.code):
        raise HTTPException(status_code=400, detail="code invalid or expired")
    verifier = payload.code_verifier
    pkce = verifier is not None
    if verifier is not None:
        if not _VERIFIER_RE.fullmatch(verifier):
            raise HTTPException(status_code=400, detail="code_verifier is malformed")
        code_key = _pkce_code_key(_challenge_for_verifier(verifier), payload.code)
    else:
        code_key = _plain_code_key(payload.code)
    claimed = _consume_cli_auth_code(conn, code_key)
    if not claimed:
        # Expired, already used, or never existed — all indistinguishable on
        # purpose so a guesser learns nothing.
        raise HTTPException(status_code=400, detail="code invalid or expired")

    user_id = claimed["user_id"]
    email = claimed["email"]
    name = server_plain_name(payload.name or "", 80) or "Agnes CLI"

    # Mint a PAT exactly as POST /auth/tokens does (typ=pat, jti=token_id,
    # token_hash for the defense-in-depth check in verify_token).
    token_id = str(uuid.uuid4())
    expires_delta = timedelta(days=_PAT_TTL_DAYS)
    jwt_token = create_access_token(
        user_id=user_id,
        email=email,
        token_id=token_id,
        typ="pat",
        expires_delta=expires_delta,
        extra_claims={"scope": "cli-login"},
    )
    expires_at = datetime.now(UTC) + expires_delta
    prefix = token_id.replace("-", "")[:8]
    token_hash = hashlib.sha256(jwt_token.encode()).hexdigest()
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name=name,
        token_hash=token_hash,
        prefix=prefix,
        expires_at=expires_at,
        # v106: the CLI login/init path mints the ANALYST default — the
        # workspace read surface follows the owner's stack even for admins.
        # Admins opt up per-workspace via `agnes init --as-admin`
        # (POST /cli/auth/rescope-surface).
        surface="stack",
    )
    log_safe(
        user_id=user_id,
        action="cli_auth.token_minted",
        resource=f"token:{token_id}",
        params={"name": name, "surface": "stack", "pkce": pkce},
    )

    return ExchangeResponse(
        token=jwt_token,
        email=email,
        expires_at=str(expires_at),
        token_id=token_id,
    )


class RescopeSurfaceRequest(BaseModel):
    ttl_minutes: int | None = Field(default=None, ge=MIN_ELEVATION_MINUTES, le=MAX_ELEVATION_MINUTES)
    code: str | None = None
    code_verifier: str | None = None


def _claim_elevation_code(conn, body: RescopeSurfaceRequest, user: dict) -> bool:
    if body.code is None and body.code_verifier is None:
        return False
    invalid = HTTPException(status_code=400, detail="elevation confirmation invalid or expired")
    code, verifier, minutes = body.code or "", body.code_verifier or "", body.ttl_minutes
    if minutes is None or not _RAW_CODE_RE.fullmatch(code) or not _VERIFIER_RE.fullmatch(verifier):
        raise invalid
    claimed = _consume_cli_auth_code(conn, _elevation_code_key(_challenge_for_verifier(verifier), code, minutes))
    if not claimed or claimed["user_id"] != user["id"]:
        raise invalid
    return True


class RescopeSurfaceResponse(BaseModel):
    token: str
    email: str
    surface: str
    expires_at: str | None
    token_id: str | None = None


def max_rescope_ancestors() -> int:
    raw = get_value("auth", "max_rescope_ancestors", default=DEFAULT_MAX_RESCOPE_ANCESTORS)
    if isinstance(raw, bool):
        return DEFAULT_MAX_RESCOPE_ANCESTORS
    try:
        limit = int(raw)
    except (TypeError, ValueError, OverflowError):
        return DEFAULT_MAX_RESCOPE_ANCESTORS
    return min(max(limit, 0), MAX_RESCOPE_ANCESTORS_CEILING)


@router.post(
    "/rescope-surface",
    response_model=RescopeSurfaceResponse,
    dependencies=[Depends(require_person_credential)],
)
def rescope_surface(
    request: Request,
    body: RescopeSurfaceRequest | None = None,
    user=Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Mint a fresh ``surface='all'`` PAT for an ADMIN caller (v106).

    The `agnes init` exchange deliberately mints ``surface='stack'`` PATs
    (workspace read surface = the owner's stack, admins included). This is
    the explicit opt-up behind ``agnes init --as-admin``: the CLI calls it
    with its freshly-saved stack PAT and persists the returned full-surface
    token instead. Requirements, both re-checked server-side per request:

    - Admin-group membership NOW — ``Depends(require_admin)`` (which also
      hard-denies agent principals before any admin lookup). A
      later demotion doesn't matter: enforcement in ``src/rbac.py``
      requires admin AND surface=all at every read, so a demoted owner's
      'all' PAT reads as stack anyway.
    - A PAT credential (not a session JWT) — this is a CLI-only surface,
      mirroring the exchange endpoint; checked below via the
      ``token_type`` stamp from ``get_current_user``.

    The caller's current PAT is left untouched (revoking it here would
    yank credentials out from under the very `agnes init` run that is
    still using it; both tokens are the same user, listed side by side in
    /auth/tokens with their surface).

    ``ttl_minutes`` (5 to 1440) mints a short elevation instead of the
    90-day token: ``agnes auth elevate`` asks for one hour and keeps the
    caller's stack PAT for when it expires.

    ``auth.cli_elevation`` decides who confirms. ``browser`` (default) needs
    the ``code`` and ``code_verifier`` from a ``POST /cli/auth/start`` the
    caller approved in a browser session for the same ``ttl_minutes``;
    ``self`` mints without it; ``off`` refuses. A request without
    ``ttl_minutes`` (``agnes init --as-admin``) needs ``self``.
    ``auth.cli_elevation_max_minutes`` caps ``ttl_minutes``.
    """
    caller = getattr(request.state, "token_payload", None) or {}
    lineage = lineage_claims(caller)
    if user.get("token_type") != "pat" or not lineage:
        raise HTTPException(status_code=403, detail="rescope requires a PAT credential (run `agnes init` first)")
    if len(lineage.get(ANCESTOR_TOKEN_IDS_CLAIM, [])) > max_rescope_ancestors():
        raise HTTPException(
            status_code=409,
            detail=(
                "this token was rescoped too many times; run `agnes auth login`, then `agnes init --as-admin` again"
            ),
        )

    ttl_minutes = body.ttl_minutes if body is not None else None
    mode = _check_elevation_allowed(ttl_minutes)
    confirmed = body is not None and _claim_elevation_code(conn, body, user)
    if mode == "browser" and not confirmed:
        raise _elevation_refusal(
            "elevation_needs_browser",
            "This server confirms admin elevation in the browser. Run `agnes auth elevate` and approve it there.",
        )

    token_id = str(uuid.uuid4())
    now = datetime.now(UTC)
    lifetime = timedelta(minutes=ttl_minutes) if ttl_minutes is not None else timedelta(days=_PAT_TTL_DAYS)
    expires_at = now + lifetime
    if isinstance(caller.get("exp"), int):
        expires_at = min(expires_at, datetime.fromtimestamp(caller["exp"], UTC))
    jwt_token = create_access_token(
        user_id=user["id"],
        email=user.get("email", ""),
        token_id=token_id,
        typ="pat",
        expires_at=expires_at,
        extra_claims={"scope": "cli-login", **lineage},
    )
    access_token_repo().create(
        id=token_id,
        user_id=user["id"],
        name=f"Agnes CLI (elevated, {ttl_minutes} min)" if ttl_minutes is not None else "Agnes CLI (--as-admin)",
        token_hash=hashlib.sha256(jwt_token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        expires_at=expires_at,
        surface="all",
    )
    log_safe(
        user_id=user["id"],
        action="cli_auth.surface_rescoped",
        resource=f"token:{token_id}",
        params={"surface": "all", "ttl_minutes": ttl_minutes, "confirmed": "browser" if confirmed else "self"},
    )
    return RescopeSurfaceResponse(
        token=jwt_token,
        email=user.get("email", ""),
        surface="all",
        expires_at=str(expires_at),
        token_id=token_id,
    )
