from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy.exc import DBAPIError

from src.audit_helpers import log_safe
from src.knowledge_import import atlassian, settings
from src.repositories import knowledge_imports_repo
from src.repositories.knowledge_imports_pg import ImportConflict

REFRESH_MARGIN = timedelta(seconds=60)
ROTATE_ATTEMPTS = 3
MAX_EMAIL_CHARS = 254
MAX_API_TOKEN_CHARS = 2048
STALE_RUN_MINUTES = 15


class ConnectError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _require_site() -> str:
    site = settings.allowed_site()
    if not site:
        raise ConnectError("allowed_site_missing")
    return site


def _require_oauth() -> tuple[str, str, str]:
    client_id = settings.client_id()
    if not client_id:
        raise ConnectError("client_id_missing")
    secret = settings.client_secret()
    if not secret:
        raise ConnectError("client_secret_missing")
    redirect_uri = settings.redirect_uri()
    if redirect_uri is None:
        raise ConnectError("public_url_unset")
    return client_id, secret, redirect_uri


def start_oauth(*, user_id: str, session_hash: str) -> str:
    from app.auth.source_connect_state import sign_connect_state

    _require_site()
    client_id, _secret, redirect_uri = _require_oauth()
    nonce = uuid.uuid4().hex
    try:
        knowledge_imports_repo().begin_flow(
            nonce=nonce, user_id=user_id, session_hash=session_hash, client_id=client_id, redirect_uri=redirect_uri
        )
    except ImportConflict as exc:
        raise ConnectError(exc.code) from None
    state = sign_connect_state(settings.CONNECTION, user_id, nonce)
    return atlassian.authorize_url(client_id=client_id, redirect_uri=redirect_uri, state=state)


def claim_flow(*, state: str, user_id: str, session_hash: str) -> dict[str, Any]:
    from app.auth.source_connect_state import ConnectStateInvalid, verify_connect_state

    try:
        data = verify_connect_state(state)
    except ConnectStateInvalid:
        raise ConnectError("state_invalid") from None
    if data["connection"] != settings.CONNECTION:
        raise ConnectError("state_invalid")
    if data["user_id"] != user_id:
        raise ConnectError("session_mismatch")
    flow = knowledge_imports_repo().consume_flow(data["nonce"])
    if flow is None:
        raise ConnectError("flow_consumed")
    if flow["user_id"] != user_id or flow["session_hash"] != session_hash:
        raise ConnectError("session_mismatch")
    if flow["client_id"] != settings.client_id() or flow["redirect_uri"] != settings.redirect_uri():
        raise ConnectError("config_changed")
    return flow


def complete_oauth(*, flow: dict[str, Any], code: str) -> dict[str, Any]:
    site = _require_site()
    client_id, secret, redirect_uri = _require_oauth()
    try:
        tokens = atlassian.exchange_code(
            client_id=client_id, client_secret=secret, code=code, redirect_uri=redirect_uri
        )
        resources = atlassian.accessible_resources(tokens.access_token)
        allowed = [r for r in resources if (urlsplit(r["url"]).hostname or "").lower() == site]
        if not allowed:
            raise ConnectError("site_not_allowed")
        who = atlassian.me(tokens.access_token)
    except atlassian.AtlassianError as exc:
        raise ConnectError("token_exchange_failed" if exc.code != "unreachable" else "unreachable") from None
    try:
        row = knowledge_imports_repo().store_connection(
            import_id=flow["import_id"],
            expected_generation=flow["generation"],
            user_id=flow["user_id"],
            auth_kind="oauth",
            cloud_id=allowed[0]["id"],
            site_url=f"https://{site}",
            account_id=who["account_id"],
            connected_account=who["label"],
            scopes=tokens.scopes,
            access_token=tokens.access_token,
            refresh_token=tokens.refresh_token,
            expires_at=tokens.expires_at,
        )
    except ImportConflict as exc:
        raise ConnectError(exc.code) from None
    if row is None:
        raise ConnectError("import_changed")
    return row


def connect_token(*, user_id: str, site: str, email: str, api_token: str) -> dict[str, Any]:
    allowed = _require_site()
    host = settings.site_host(site)
    if host is None:
        raise ConnectError("site_invalid")
    if host != allowed:
        raise ConnectError("site_not_allowed")
    email = email.strip()
    if not email or len(email) > MAX_EMAIL_CHARS or "@" not in email or ":" in email or not email.isprintable():
        raise ConnectError("email_invalid")
    if (
        not api_token
        or len(api_token) > MAX_API_TOKEN_CHARS
        or not api_token.isprintable()
        or api_token != api_token.strip()
    ):
        raise ConnectError("token_invalid")
    repo = knowledge_imports_repo()
    try:
        import_id, generation = repo.reserve_attempt(user_id)
    except ImportConflict as exc:
        raise ConnectError(exc.code) from None
    try:
        who = atlassian.verify_api_token(host, email, api_token)
        cloud_id = atlassian.tenant_cloud_id(host)
    except atlassian.AtlassianError as exc:
        raise ConnectError("credentials_rejected" if exc.code == "unauthorized" else "unreachable") from None
    try:
        row = repo.store_connection(
            import_id=import_id,
            expected_generation=generation,
            user_id=user_id,
            auth_kind="token",
            cloud_id=cloud_id,
            site_url=f"https://{host}",
            account_id=who["account_id"],
            connected_account=email,
            scopes=None,
            access_token=api_token,
            refresh_token=None,
            expires_at=None,
        )
    except ImportConflict as exc:
        raise ConnectError(exc.code) from None
    if row is None:
        raise ConnectError("import_changed")
    return row


def ensure_access_token(
    import_id: str, generation: int, *, now: datetime | None = None, fence: tuple[str, str] | None = None
) -> str:
    repo = knowledge_imports_repo()
    creds = repo.credentials(import_id, generation)
    if creds is None:
        raise ConnectError("import_unavailable")
    if creds["auth_kind"] == "token":
        return creds["access_token"]
    current = now or datetime.now(UTC)
    expires_at = creds["token_expires_at"]
    if expires_at is not None and expires_at - current > REFRESH_MARGIN:
        return creds["access_token"]
    return _refresh(import_id, generation, creds, fence)


def _needs_reconnect(
    import_id: str, generation: int, token_generation: int, fence: tuple[str, str] | None = None
) -> ConnectError:
    if knowledge_imports_repo().mark_needs_reconnect(
        import_id, expected_generation=generation, expected_token_generation=token_generation, fence=fence
    ):
        log_safe(
            user_id=None,
            action="knowledge_import.reconnect_required",
            resource=f"knowledge_import:{import_id}",
            params={"reason": "invalid_grant"},
        )
    return ConnectError("reconnect_required")


def _refresh(import_id: str, generation: int, creds: dict[str, Any], fence: tuple[str, str] | None = None) -> str:
    repo = knowledge_imports_repo()
    token_generation = creds["token_generation"]
    if not creds["refresh_token"]:
        raise _needs_reconnect(import_id, generation, token_generation, fence)
    client_id, secret, _redirect = _require_oauth()
    try:
        tokens = atlassian.refresh_tokens(
            client_id=client_id, client_secret=secret, refresh_token=creds["refresh_token"]
        )
    except atlassian.AtlassianError as exc:
        if exc.code == "invalid_grant":
            raise _needs_reconnect(import_id, generation, token_generation, fence) from None
        raise ConnectError("refresh_failed") from None
    for attempt in range(ROTATE_ATTEMPTS):
        try:
            stored = repo.rotate_tokens(
                import_id,
                expected_generation=generation,
                expected_token_generation=token_generation,
                access_token=tokens.access_token,
                refresh_token=tokens.refresh_token,
                expires_at=tokens.expires_at,
                fence=fence,
            )
            break
        except DBAPIError:
            if attempt == ROTATE_ATTEMPTS - 1:
                raise ConnectError("persist_failed") from None
            time.sleep(0.5 * (attempt + 1))
    if stored:
        return tokens.access_token
    latest = repo.credentials(import_id, generation)
    if latest is None:
        raise ConnectError("import_unavailable")
    return latest["access_token"]


def run_sweep() -> dict[str, int]:
    repo = knowledge_imports_repo()
    closed = repo.sweep_expired(settings.credential_max_age_days())
    for import_id in closed:
        log_safe(
            user_id=None,
            action="knowledge_import.close",
            resource=f"knowledge_import:{import_id}",
            params={"reason": "credential_deadline"},
        )
    orphaned = repo.fail_orphaned_runs(STALE_RUN_MINUTES)
    for import_id in orphaned:
        log_safe(
            user_id=None,
            action="knowledge_import.inventory_finish",
            resource=f"knowledge_import:{import_id}",
            params={"state": "inventory_failed", "error": "worker_lost"},
        )
    orphaned_runs = repo.fail_orphaned_import_runs(STALE_RUN_MINUTES)
    for import_id in orphaned_runs:
        log_safe(
            user_id=None,
            action="knowledge_import.run_finish",
            resource=f"knowledge_import:{import_id}",
            params={"state": "failed", "error": "worker_lost"},
        )
    purged = repo.purge_closed(settings.retention_days())
    return {"closed": len(closed), "purged": purged, "orphaned": len(orphaned) + len(orphaned_runs)}
