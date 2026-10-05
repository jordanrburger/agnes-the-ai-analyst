from __future__ import annotations

import logging
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from app.coordination.base import CoordinationUnavailable
from app.coordination.factory import coordination
from app.coordination.leases import default_holder_id
from connectors.mcp.oauth_client import (
    DEFAULT_TIMEOUT_SEC,
    OAuthTokenError,
    OAuthTransportError,
    is_invalid_grant_error,
)
from src.audit_helpers import log_safe
from src.source_access import google_oauth
from src.source_access.refusals import SourceAccessRefusal

logger = logging.getLogger(__name__)

AUDIT_REFRESH_FAILED = "source_access.token_refresh_failed"
AUDIT_CREDENTIAL_REJECTED = "source_access.credential_rejected"

_REFRESH_SKEW_S = 60
_COOLDOWN_S = 60.0
_FALLBACK_LIFETIME_S = 300
_LEASE_POLL_ATTEMPTS = 10
_LEASE_POLL_INTERVAL_S = 0.2
_LEASE_MARGIN_S = 60

_GUARD = threading.Lock()
_LOCKS: dict[tuple[str, str], threading.Lock] = {}
_COOLDOWN: dict[tuple[str, str], tuple[float, int, bool]] = {}
_LOCK_WAIT_MARGIN_S = 5


def reset_for_tests() -> None:
    with _GUARD:
        _LOCKS.clear()
        _COOLDOWN.clear()


def _repo() -> Any:
    from src.repositories import source_user_credentials_repo

    return source_user_credentials_repo()


def _lease_ttl_s() -> int:
    return int(DEFAULT_TIMEOUT_SEC) + _LEASE_MARGIN_S


def _lock_for(key: tuple[str, str]) -> threading.Lock:
    with _GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = _LOCKS[key] = threading.Lock()
        return lock


def _lock_wait_s() -> float:
    return DEFAULT_TIMEOUT_SEC + _LOCK_WAIT_MARGIN_S


def _cooldown(key: tuple[str, str], generation: int) -> bool | None:
    with _GUARD:
        entry = _COOLDOWN.get(key)
        if entry is None:
            return None
        deadline, gen, revoked = entry
        if gen != generation or time.monotonic() >= deadline:
            del _COOLDOWN[key]
            return None
        return revoked


def _start_cooldown(key: tuple[str, str], generation: int, *, revoked: bool = False) -> None:
    with _GUARD:
        _COOLDOWN[key] = (time.monotonic() + _COOLDOWN_S, generation, revoked)


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _needs_refresh(row: dict) -> bool:
    expires_at = row.get("expires_at")
    if expires_at is None:
        return True
    return _as_utc(expires_at) - datetime.now(UTC) <= timedelta(seconds=_REFRESH_SKEW_S)


def _still_valid(row: dict) -> bool:
    expires_at = row.get("expires_at")
    return expires_at is not None and _as_utc(expires_at) > datetime.now(UTC)


def _checked(row: dict | None, user_id: str, connection_key: str) -> dict:
    if row is None:
        raise SourceAccessRefusal("credential_missing", connection=connection_key, user_id=user_id)
    if row.get("status") != "active":
        raise SourceAccessRefusal("credential_expired", connection=connection_key, user_id=user_id)
    return row


def _token(row: dict) -> tuple[str, int]:
    return row["access_token"], int(row["generation"])


def _unavailable(user_id: str, connection_key: str, hint: str | None = None) -> SourceAccessRefusal:
    return SourceAccessRefusal("source_unavailable", connection=connection_key, hint=hint, user_id=user_id)


def get_valid_access_token(user_id: str, connection_key: str = "bigquery") -> tuple[str, int]:
    row = _checked(_repo().get(connection_key, user_id), user_id, connection_key)
    if _cooldown((connection_key, user_id), int(row["generation"])):
        raise SourceAccessRefusal("credential_expired", connection=connection_key, user_id=user_id)
    if not _needs_refresh(row):
        return _token(row)
    return _refresh_single_flight(user_id, connection_key)


def _decide_without_refresh(
    row: dict, key: tuple[str, str], user_id: str, connection_key: str
) -> tuple[str, int] | None:
    if not _needs_refresh(row):
        return _token(row)
    if not row.get("refresh_token"):
        if _still_valid(row):
            return _token(row)
        raise SourceAccessRefusal("credential_expired", connection=connection_key, user_id=user_id)
    revoked = _cooldown(key, int(row["generation"]))
    if revoked:
        raise SourceAccessRefusal("credential_expired", connection=connection_key, user_id=user_id)
    if revoked is not None:
        if _still_valid(row):
            return _token(row)
        raise _unavailable(
            user_id, connection_key, "A recent attempt to renew your connection failed. Retry in a minute."
        )
    return None


def _refresh_single_flight(user_id: str, connection_key: str) -> tuple[str, int]:
    key = (connection_key, user_id)
    repo = _repo()
    lock = _lock_for(key)
    if not lock.acquire(timeout=_lock_wait_s()):
        raise _unavailable(user_id, connection_key)
    try:
        row = _checked(repo.get(connection_key, user_id), user_id, connection_key)
        decided = _decide_without_refresh(row, key, user_id, connection_key)
        if decided is not None:
            return decided

        lease_name = f"source_cred_refresh:{connection_key}:{user_id}"
        holder_id = default_holder_id()
        try:
            acquired = coordination().lease_acquire(lease_name, holder_id, ttl_s=_lease_ttl_s())
        except CoordinationUnavailable:
            acquired = True

        if not acquired:
            return _await_other_refresh(repo, user_id, connection_key)

        try:
            row = _checked(repo.get(connection_key, user_id), user_id, connection_key)
            decided = _decide_without_refresh(row, key, user_id, connection_key)
            if decided is not None:
                return decided
            return _refresh(repo, row, key, user_id, connection_key)
        finally:
            try:
                coordination().lease_release(lease_name, holder_id)
            except CoordinationUnavailable:
                pass
    finally:
        lock.release()


def _await_other_refresh(repo: Any, user_id: str, connection_key: str) -> tuple[str, int]:
    row: dict = {}
    for _ in range(_LEASE_POLL_ATTEMPTS):
        time.sleep(_LEASE_POLL_INTERVAL_S)
        row = _checked(repo.get(connection_key, user_id), user_id, connection_key)
        if not _needs_refresh(row):
            return _token(row)
    if _still_valid(row):
        return _token(row)
    raise _unavailable(user_id, connection_key, "Your connection is being renewed. Retry in a moment.")


def _audit_failure(user_id: str, connection_key: str, generation: int, error: str) -> None:
    log_safe(
        user_id=user_id,
        action=AUDIT_REFRESH_FAILED,
        resource=f"source_credential:{connection_key}",
        params={"connection": connection_key, "error": error, "generation": generation},
        result="error",
    )


def reject_credential(user_id: str, connection_key: str, *, generation: int, error: str) -> None:
    _start_cooldown((connection_key, user_id), generation, revoked=True)
    logger.warning(
        "source rejected the delegated credential for connection=%s user=%s (%s); marking expired",
        connection_key,
        user_id,
        error,
    )
    try:
        marked = bool(_repo().mark_expired(connection_key, user_id, expected_generation=generation))
    except Exception:
        logger.exception("could not mark source credential expired for connection=%s user=%s", connection_key, user_id)
        marked = False
    log_safe(
        user_id=user_id,
        action=AUDIT_CREDENTIAL_REJECTED,
        resource=f"source_credential:{connection_key}",
        params={"connection": connection_key, "error": error, "generation": generation, "marked": marked},
        result="error",
    )


def _refresh(repo: Any, row: dict, key: tuple[str, str], user_id: str, connection_key: str) -> tuple[str, int]:
    generation = int(row["generation"])
    try:
        token_set = google_oauth.refresh(row["refresh_token"])
    except SourceAccessRefusal as exc:
        raise SourceAccessRefusal(
            exc.reason, connection=connection_key, hint=exc.hint, status_code=exc.status_code, user_id=user_id
        ) from exc
    except OAuthTokenError as exc:
        revoked = is_invalid_grant_error(exc)
        _start_cooldown(key, generation, revoked=revoked)
        if revoked:
            _audit_failure(user_id, connection_key, generation, "invalid_grant")
            logger.warning(
                "source credential refresh invalid_grant for connection=%s user=%s; marking expired",
                connection_key,
                user_id,
            )
            try:
                marked = repo.mark_expired(connection_key, user_id, expected_generation=generation)
            except Exception:
                logger.exception(
                    "could not mark source credential expired for connection=%s user=%s", connection_key, user_id
                )
                marked = True
            if marked:
                raise SourceAccessRefusal("credential_expired", connection=connection_key, user_id=user_id) from exc
            return _after_lost_race(repo, user_id, connection_key)
        kind = "transport" if isinstance(exc, OAuthTransportError) else "token_error"
        return _after_transient_failure(row, user_id, connection_key, generation, kind, exc)
    except Exception as exc:  # noqa: BLE001
        _start_cooldown(key, generation)
        return _after_transient_failure(row, user_id, connection_key, generation, "error", exc)

    lifetime = token_set.expires_in if token_set.expires_in is not None else _FALLBACK_LIFETIME_S
    expires_at = datetime.now(UTC) + timedelta(seconds=lifetime)
    if repo.update_tokens(
        connection_key,
        user_id,
        access_token=token_set.access_token,
        expires_at=expires_at,
        expected_generation=generation,
        refresh_token=token_set.refresh_token,
    ):
        return token_set.access_token, generation
    return _after_lost_race(repo, user_id, connection_key)


def _after_transient_failure(
    row: dict, user_id: str, connection_key: str, generation: int, kind: str, exc: BaseException
) -> tuple[str, int]:
    _audit_failure(user_id, connection_key, generation, kind)
    logger.warning(
        "source credential refresh failed for connection=%s user=%s (%s: %s); backing off %.0fs",
        connection_key,
        user_id,
        kind,
        type(exc).__name__,
        _COOLDOWN_S,
    )
    if _still_valid(row):
        return _token(row)
    raise _unavailable(user_id, connection_key) from exc


def _after_lost_race(repo: Any, user_id: str, connection_key: str) -> tuple[str, int]:
    row = _checked(repo.get(connection_key, user_id), user_id, connection_key)
    if not _needs_refresh(row) or _still_valid(row):
        return _token(row)
    raise _unavailable(user_id, connection_key, "Your connection changed while it was being renewed. Retry.")
