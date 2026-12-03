from __future__ import annotations

import logging
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from app.auth.dependencies import get_current_user, get_optional_user
from app.auth.providers import google_data_oauth as google_oauth
from app.auth.source_connect_state import ConnectStateInvalid, sign_connect_state, verify_connect_state
from app.chat.session_principal_guard import deny_principal
from app.secrets_vault import VaultKeyNotConfiguredError
from app.instance_config import get_instance_brand_short
from connectors.mcp.oauth_client import OAuthTokenError, OAuthTransportError, generate_pkce_pair
from src.audit_helpers import log_safe
from src.net.ssrf_safe_client import SSRFRejected
from src.repositories import source_oauth_flows_repo, source_user_credentials_repo
from src.source_access.modes import any_bigquery_passthrough
from src.source_access.principal import PassthroughHuman, resolve_passthrough_human
from src.source_access.refusals import EnforcementUnresolvable, SourceAccessRefusal

if TYPE_CHECKING:
    from app.services.connection_popularity import InstancePopularity

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/source-credentials", tags=["source-credentials"])

SUPPORTED_CONNECTIONS: tuple[str, ...] = ("bigquery",)

CONNECTION_LABELS: dict[str, str] = {"bigquery": "Google (BigQuery)"}
CONNECTION_SUMMARIES: dict[str, str] = {"bigquery": "Query BigQuery data with your own Google account."}

CALLBACK_PATH = "/api/source-credentials/callback"

SIGN_IN_SOURCE = "google_sign_in"

_CONNECT_RATE_LIMIT_PM = 6

SOURCE_CONNECT_ERROR_MESSAGES: dict[str, str] = {
    "as_denied": "you declined the authorization request",
    "as_rejected": "the authorization server rejected the request",
    "as_invalid_scope": "the authorization server rejected the requested scope",
    "as_server_error": "the authorization server reported an internal error",
    "as_unavailable": "the authorization server is temporarily unavailable — try again",
    "as_error": "the authorization server returned an error — try again",
    "missing_code_or_state": "the authorization server's redirect was incomplete — try again",
    "state_invalid": "the connect request is invalid or expired — try again",
    "flow_consumed": "the connect request was already used or expired — try again",
    "session_mismatch": "the connect request does not match your session — try again",
    "identity_mismatch": "connect the Google account that matches your sign-in (same, verified email)",
    "identity_unverified": "Google's identity for the connected account could not be verified — try again",
    "principal_unresolvable": "only a person signed in as themselves can connect an account",
    "google_not_configured": "Google sign-in is not configured on this server — contact your admin",
    "public_url_unset": "the server's public URL is not configured — contact your admin",
    "token_exchange_failed": "token exchange with Google failed — try again or contact your admin",
    "as_unreachable": "could not reach Google — try again or contact your admin",
    "vault_key_not_configured": "the server's vault key is not configured — contact your admin",
    "rate_limited": "too many connect attempts — wait a minute and try again",
    "scope_not_granted": "Google did not grant access to BigQuery — connect again and tick the BigQuery box",
    "passthrough_not_enabled": "no BigQuery table reads with your own account on this server, so there is nothing to connect",
    "enforcement_unresolvable": "the server could not check whether BigQuery reads with your account right now — try again",
}

_UPSTREAM_ERRORS: dict[str, str] = {
    "access_denied": "as_denied",
    "invalid_request": "as_rejected",
    "unauthorized_client": "as_rejected",
    "unsupported_response_type": "as_rejected",
    "invalid_scope": "as_invalid_scope",
    "server_error": "as_server_error",
    "temporarily_unavailable": "as_unavailable",
}


class SourceCredentialStatus(BaseModel):
    connection: str
    connected: bool
    status: str
    display_key: str | None = None
    updated_at: str | None = None
    required: bool


def _err_redirect(code: str) -> RedirectResponse:
    if code not in SOURCE_CONNECT_ERROR_MESSAGES:
        code = "connect_failed"
    return RedirectResponse(url=f"/settings/connections?connect_error={quote(code)}", status_code=303)


def _audit_refusal(user_id: str, connection: str, reason: str) -> None:
    log_safe(
        user_id=user_id,
        action="source_access.connect_refused",
        resource=f"source_connection:{connection}",
        params={"connection": connection, "reason": reason},
    )


def _refused(user_id: str, connection: str, reason: str, next_path: str = "") -> RedirectResponse:
    _audit_refusal(user_id, connection, reason)
    if next_path:
        return RedirectResponse(url=next_path, status_code=303)
    return _err_redirect(reason)


def _state_next(state: str | None, user_id: str) -> str:
    if not state:
        return ""
    try:
        data = verify_connect_state(state)
    except ConnectStateInvalid:
        return ""
    if data["user_id"] != user_id:
        return ""
    return _safe_next(data.get("next"))


def _ascii_domain(domain: str) -> str | None:
    if domain.isascii():
        return domain.lower()
    try:
        encoded = domain.encode("idna")
    except UnicodeError:
        return None
    if encoded.decode("idna") != domain:
        return None
    return encoded.decode("ascii").lower()


def _comparable_address(email: object) -> tuple[str, str] | None:
    if not isinstance(email, str):
        return None
    local, at, domain = email.strip().rpartition("@")
    if not at or not local or not domain:
        return None
    ascii_domain = _ascii_domain(domain)
    if ascii_domain is None:
        return None
    return (local.lower() if local.isascii() else local), ascii_domain


def identity_matches(claims: dict, email: str) -> bool:
    if claims.get("email_verified") is not True:
        return False
    google = _comparable_address(claims.get("email"))
    return google is not None and google == _comparable_address(email)


def store_source_credential(
    connection: str,
    user_id: str,
    *,
    access_token: str,
    refresh_token: str | None,
    expires_in: int | None,
    scopes: str | None,
    subject: str,
    display_key: str,
    source: str,
) -> None:
    expires_at = datetime.now(UTC) + timedelta(seconds=expires_in) if expires_in else None
    source_user_credentials_repo().upsert(
        connection,
        user_id,
        access_token=access_token,
        refresh_token=refresh_token,
        expires_at=expires_at,
        scopes=scopes,
        subject=subject,
        display_key=display_key,
    )
    log_safe(
        user_id=user_id,
        action="source_access.connect",
        resource=f"source_connection:{connection}",
        params={"connection": connection, "offline_access": bool(refresh_token), "source": source},
    )


def _sign_in_expires_in(token: dict) -> int | None:
    value = token.get("expires_in")
    if isinstance(value, int | float) and not isinstance(value, bool) and value > 0:
        return int(value)
    return None


def capture_sign_in_credential(user: dict, token: dict) -> bool:
    try:
        return _capture_sign_in_credential(user, token)
    except Exception as exc:  # noqa: BLE001
        logger.warning("google sign-in: source credential not stored: %s", type(exc).__name__)
        return False


def scope_granted(scopes: str | None) -> bool:
    return google_oauth.DATA_SCOPE in str(scopes or "").split()


def _capture_sign_in_credential(user: dict, token: dict) -> bool:
    if not any_bigquery_passthrough():
        return False
    granted = str(token.get("scope") or "").split()
    if not scope_granted(token.get("scope")):
        _audit_refusal(resolve_passthrough_human(user).user_id, "bigquery", "scope_not_granted")
        return False
    access_token = token.get("access_token")
    refresh_token = token.get("refresh_token")
    if not isinstance(access_token, str) or not access_token or not isinstance(refresh_token, str) or not refresh_token:
        return False
    human = resolve_passthrough_human(user)
    claims = token.get("userinfo") or {}
    subject = claims.get("sub")
    if not identity_matches(claims, human.email) or not isinstance(subject, str) or not subject:
        logger.warning(
            f"google sign-in: Google identity does not match the {get_instance_brand_short()} account; source credential not stored"
        )
        _audit_refusal(human.user_id, "bigquery", "identity_mismatch")
        return False
    store_source_credential(
        "bigquery",
        human.user_id,
        access_token=access_token,
        refresh_token=refresh_token,
        expires_in=_sign_in_expires_in(token),
        scopes=" ".join(granted),
        subject=subject,
        display_key=claims["email"],
        source=SIGN_IN_SOURCE,
    )
    return True


def _revoke_quietly(token: str | None, why: str) -> bool:
    if not token:
        return False
    try:
        return bool(google_oauth.revoke(token))
    except Exception:  # noqa: BLE001
        logger.warning("source credential %s: revoke raised", why)
        return False


def _require_supported(connection: str) -> None:
    if connection not in SUPPORTED_CONNECTIONS:
        raise HTTPException(status_code=404, detail="unknown_source_connection")


def _human(user: Any) -> PassthroughHuman:
    deny_principal(user)
    return resolve_passthrough_human(user)


def _connect_rate_limited(connection: str, user_id: str) -> bool:
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination

    window = int(time.time() // 60)
    try:
        count = coordination().incr(f"source_connect_rate:{connection}:{user_id}:{window}", ttl_s=120)
    except CoordinationUnavailable:
        from app.api.mcp_policy import RateLimited, check_rate_limit

        try:
            check_rate_limit(f"source-connect:{connection}", user_id, _CONNECT_RATE_LIMIT_PM)
        except RateLimited:
            return True
        return False
    return count > _CONNECT_RATE_LIMIT_PM


def _connect_needed_code(connection: str) -> str | None:
    if connection != "bigquery":
        return None
    try:
        return None if any_bigquery_passthrough() else "passthrough_not_enabled"
    except EnforcementUnresolvable:
        return "enforcement_unresolvable"


def _redirect_uri() -> str | None:
    from app.instance_config import get_public_url

    base = get_public_url()
    return f"{base}{CALLBACK_PATH}" if base else None


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _required(connection: str) -> bool:
    if connection != "bigquery":
        return False
    try:
        return any_bigquery_passthrough()
    except EnforcementUnresolvable:
        return False


def connection_cards(user: dict, *, popularity: InstancePopularity | None = None) -> list[dict[str, Any]]:
    from app.services.connection_popularity import credential_key
    from src.repository_errors import RequiresPostgresBackend

    try:
        creds = source_user_credentials_repo()
        human = resolve_passthrough_human(user)
    except (RequiresPostgresBackend, SourceAccessRefusal):
        return []
    rows = {r["connection_key"]: r for r in creds.list_for_user(human.user_id)}
    cards: list[dict[str, Any]] = []
    for connection in SUPPORTED_CONNECTIONS:
        row = rows.get(connection)
        required = _required(connection)
        if row is None and not required:
            continue
        status = (row.get("status") or "active") if row else "not_connected"
        cards.append(
            {
                "connection": connection,
                "label": CONNECTION_LABELS.get(connection, connection),
                "status": status,
                "connected": status == "active",
                "stored": row is not None,
                "required": required,
                "display_key": row.get("display_key") if row else None,
                "updated_at": _iso(row.get("updated_at")) if row else None,
                "display_name": CONNECTION_LABELS.get(connection, connection),
                "summary": CONNECTION_SUMMARIES.get(connection, ""),
                "category": "Data",
                "user_count": popularity.user_count(credential_key(connection)) if popularity else None,
                "popular": popularity.is_popular(credential_key(connection)) if popularity else False,
            }
        )
    return cards


def apply_source_banner(
    banner: dict[str, str], cards: list[dict[str, Any]], *, connected: str, connect_error: str
) -> dict[str, str]:
    from app.api.mcp_oauth_connect import CONNECT_ERROR_MESSAGES

    card = next((c for c in cards if c["connection"] == connected), None)
    if card is not None and card["connected"]:
        banner["connected_source"] = connected
        banner["connected_name"] = card["label"]
    if connect_error in SOURCE_CONNECT_ERROR_MESSAGES and connect_error not in CONNECT_ERROR_MESSAGES:
        banner["connect_error"] = SOURCE_CONNECT_ERROR_MESSAGES[connect_error]
    return banner


CONNECT_OFFERED_KEY = "source_connect_offered_at"
_CONNECT_OFFER_QUIET_S = 600


def _safe_next(candidate: str | None) -> str:
    from app.auth._common import safe_next_path

    return safe_next_path(candidate, default="") if candidate else ""


def _needs_connect_after_sign_in(user_id: str) -> bool:
    try:
        if not any_bigquery_passthrough():
            return False
        row = source_user_credentials_repo().get("bigquery", user_id)
    except Exception as exc:  # noqa: BLE001
        logger.info("sign-in: BigQuery connect step skipped: %s", type(exc).__name__)
        return False
    return row is None or row.get("status") != "active"


def connect_after_sign_in(session: dict, user_id: str, target: str, *, provider: str) -> str:
    if provider == "google" or target.startswith("/api/source-credentials/"):
        return target
    offered = session.get(CONNECT_OFFERED_KEY)
    if isinstance(offered, int | float) and time.time() - offered < _CONNECT_OFFER_QUIET_S:
        return target
    if not _needs_connect_after_sign_in(user_id):
        return target
    session[CONNECT_OFFERED_KEY] = time.time()
    return f"/api/source-credentials/bigquery/connect?next={quote(target, safe='')}"


async def sign_in_landing(request: Any, user_id: str, target: str, *, provider: str) -> str:
    from starlette.concurrency import run_in_threadpool

    try:
        return await run_in_threadpool(connect_after_sign_in, request.session, user_id, target, provider=provider)
    except Exception as exc:  # noqa: BLE001
        logger.warning("sign-in: BigQuery connect step failed: %s", type(exc).__name__)
        return target


def _failure(next_path: str, code: str) -> RedirectResponse:
    if next_path:
        return RedirectResponse(url=next_path, status_code=303)
    return _err_redirect(code)


@router.get("/{connection}/connect", response_class=RedirectResponse)
def connect_source_credential(connection: str, next: str | None = None, user: dict | None = Depends(get_optional_user)):
    """Start connecting your own account for ``connection``: 302 to Google's consent screen.

    A browser navigation (the Connect button on ``/settings/connections``, the link
    in a ``credential_missing`` refusal, or the URL ``agnes sources connect``
    prints). Without a session it bounces through login and returns here.
    Failures land back on ``/settings/connections`` with a fixed banner code.
    """
    next_path = _safe_next(next)
    if user is None:
        here = f"/api/source-credentials/{connection}/connect" + (
            f"?next={quote(next_path, safe='')}" if next_path else ""
        )
        return RedirectResponse(url=f"/login?next={quote(here, safe='')}", status_code=303)
    _require_supported(connection)
    flows = source_oauth_flows_repo()
    try:
        human = _human(user)
    except (SourceAccessRefusal, HTTPException):
        return _failure(next_path, "principal_unresolvable")

    not_needed = _connect_needed_code(connection)
    if not_needed is not None:
        return _failure(next_path, not_needed)
    if _connect_rate_limited(connection, human.user_id):
        return _failure(next_path, "rate_limited")

    redirect_uri = _redirect_uri()
    if redirect_uri is None:
        return _failure(next_path, "public_url_unset")
    try:
        google_oauth.google_client_credentials()
    except SourceAccessRefusal:
        return _failure(next_path, "google_not_configured")

    verifier, challenge = generate_pkce_pair()
    nonce = uuid.uuid4().hex
    try:
        flows.create(nonce, human.user_id, connection, verifier)
    except VaultKeyNotConfiguredError:
        return _failure(next_path, "vault_key_not_configured")

    url = google_oauth.consent_url(
        state=sign_connect_state(connection, human.user_id, nonce, next_path or None),
        redirect_uri=redirect_uri,
        code_challenge=challenge,
        login_hint=human.email,
    )
    return RedirectResponse(url=url, status_code=302)


@router.get("/callback", response_class=RedirectResponse)
def source_credential_callback(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    error_description: str | None = None,
    user: dict | None = Depends(get_optional_user),
):
    """Google redirects the browser here after consent (or refusal).

    A landing page, not a JSON API: every outcome is a 303 to
    ``/settings/connections`` — ``?connected=<connection>`` on success, else
    ``?connect_error=<code>``. ``error_description`` is accepted and ignored:
    it is attacker-controllable text on a URL anyone can craft.
    """
    del error_description
    if user is None:
        return RedirectResponse(url="/login?next=/settings/connections", status_code=303)
    flows = source_oauth_flows_repo()
    try:
        human = _human(user)
    except (SourceAccessRefusal, HTTPException):
        return _err_redirect("principal_unresolvable")
    next_path = _state_next(state, human.user_id)

    if error:
        logger.info("source credential callback: upstream error param received")
        return _failure(next_path, _UPSTREAM_ERRORS.get(error, "as_error"))
    if not code or not state:
        return _failure(next_path, "missing_code_or_state")

    try:
        state_data = verify_connect_state(state)
    except ConnectStateInvalid as exc:
        logger.info("source credential callback: %s", exc)
        return _failure(next_path, "state_invalid")
    connection = state_data["connection"]
    if connection not in SUPPORTED_CONNECTIONS:
        return _failure(next_path, "state_invalid")
    if state_data["user_id"] != human.user_id:
        logger.warning("source credential callback: state minted for another user")
        return _refused(human.user_id, connection, "session_mismatch", next_path)

    flow = flows.consume(state_data["nonce"])
    if flow is None:
        return _refused(human.user_id, connection, "flow_consumed", next_path)
    if flow["user_id"] != human.user_id or flow["connection_key"] != connection:
        logger.warning("source credential callback: flow does not match state")
        return _refused(human.user_id, connection, "session_mismatch", next_path)

    redirect_uri = _redirect_uri()
    if redirect_uri is None:
        return _failure(next_path, "public_url_unset")

    try:
        token_set = google_oauth.exchange_code(
            code=code, redirect_uri=redirect_uri, code_verifier=flow["code_verifier"]
        )
    except SourceAccessRefusal:
        return _failure(next_path, "google_not_configured")
    except OAuthTransportError:
        logger.warning("source credential callback: Google token endpoint unreachable")
        return _failure(next_path, "as_unreachable")
    except OAuthTokenError:
        logger.warning("source credential callback: Google token exchange failed")
        return _failure(next_path, "token_exchange_failed")
    except SSRFRejected:
        logger.warning("source credential callback: Google token endpoint address rejected")
        return _failure(next_path, "as_unreachable")

    try:
        claims = google_oauth.id_token_claims(token_set)
    except SourceAccessRefusal:
        return _refused(human.user_id, connection, "identity_unverified", next_path)
    if not identity_matches(claims, human.email):
        logger.warning("source credential callback: Google account does not match the signed-in user")
        return _refused(human.user_id, connection, "identity_mismatch", next_path)
    if not scope_granted(token_set.scopes):
        logger.info("source credential callback: the BigQuery scope was not granted")
        return _refused(human.user_id, connection, "scope_not_granted", next_path)

    try:
        store_source_credential(
            connection,
            human.user_id,
            access_token=token_set.access_token,
            refresh_token=token_set.refresh_token,
            expires_in=token_set.expires_in,
            scopes=token_set.scopes,
            subject=claims["sub"],
            display_key=claims["email"],
            source="connect",
        )
    except VaultKeyNotConfiguredError:
        return _failure(next_path, "vault_key_not_configured")

    if next_path:
        return RedirectResponse(url=next_path, status_code=303)
    return RedirectResponse(url=f"/settings/connections?connected={quote(connection)}", status_code=303)


@router.get("", response_model=list[SourceCredentialStatus])
def list_source_credentials(user: dict = Depends(get_current_user)) -> list[SourceCredentialStatus]:
    """Your own source credentials: one entry per connectable source, never token material.

    ``required`` is true when the source reads with each person's own
    credential (BigQuery ``enforcement_mode: passthrough``), i.e. when an
    unconnected account is refused.
    """
    creds = source_user_credentials_repo()
    human = resolve_passthrough_human(user)
    rows = {r["connection_key"]: r for r in creds.list_for_user(human.user_id)}
    out: list[SourceCredentialStatus] = []
    for connection in SUPPORTED_CONNECTIONS:
        row = rows.get(connection)
        status = (row.get("status") or "active") if row else "not_connected"
        out.append(
            SourceCredentialStatus(
                connection=connection,
                connected=status == "active",
                status=status,
                display_key=row.get("display_key") if row else None,
                updated_at=_iso(row.get("updated_at")) if row else None,
                required=_required(connection),
            )
        )
    return out


@router.delete("/{connection}", status_code=204)
def disconnect_source_credential(connection: str, user: dict = Depends(get_current_user)) -> Response:
    """Drop your own credential for ``connection`` and revoke it at Google (best effort).

    Idempotent: 204 whether or not a credential was stored. A failed or slow
    revocation never blocks the delete.
    """
    _require_supported(connection)
    creds = source_user_credentials_repo()
    human = _human(user)
    try:
        row = creds.get(connection, human.user_id)
    except Exception:  # noqa: BLE001
        logger.warning("source credential disconnect: stored credential unreadable; deleting without revoke")
        row = None
    deleted = creds.delete(connection, human.user_id)
    revoked = False
    if row is not None:
        revoked = _revoke_quietly(row.get("refresh_token") or row.get("access_token"), "disconnect")
    log_safe(
        user_id=human.user_id,
        action="source_access.disconnect",
        resource=f"source_connection:{connection}",
        params={"connection": connection, "deleted": bool(deleted), "revoked": revoked},
    )
    return Response(status_code=204)
