from __future__ import annotations

import logging
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import Any, Self

from app.auth.providers import google_data_oauth as google_oauth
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
from src.source_access.refusals import SourceAccessRefusal

logger = logging.getLogger(__name__)

AUDIT_REFRESH_FAILED = "source_access.token_refresh_failed"
AUDIT_CREDENTIAL_REJECTED = "source_access.credential_rejected"

_REFRESH_SKEW_S = 60
_RENEWAL_MIN_LIFETIME_S = 300
_UNBOUNDED_READ_S = 600
_MAX_HANDOUT_LIFETIME_S = 1800
_COOLDOWN_S = 60.0
_FALLBACK_LIFETIME_S = 300
_LEASE_POLL_INTERVAL_S = 0.05
_LEASE_POLL_MAX_INTERVAL_S = 1.0
_LEASE_WAIT_MAX_S = 15.0
_LEASE_MARGIN_S = 10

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


def _lease_wait_budget_s() -> float:
    from connectors.bigquery.delegated import query_timeout_s

    deadline = query_timeout_s()
    return _LEASE_WAIT_MAX_S if deadline is None else min(deadline, _LEASE_WAIT_MAX_S)


class _LeaseRenewal:
    def __init__(self, name: str, holder_id: str, ttl_s: int):
        self._name = name
        self._holder_id = holder_id
        self._ttl_s = ttl_s
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="source-cred-lease-renewal", daemon=True)

    def _run(self) -> None:
        while not self._stop.wait(self._ttl_s / 3):
            try:
                if not coordination().lease_renew(self._name, self._holder_id, ttl_s=self._ttl_s):
                    return
            except CoordinationUnavailable:
                return

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join(timeout=self._ttl_s)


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


def handout_lifetime_s() -> float:
    from connectors.bigquery.delegated import query_timeout_s

    deadline = query_timeout_s()
    read_s = deadline if deadline is not None else _UNBOUNDED_READ_S
    return min(read_s + _REFRESH_SKEW_S, _MAX_HANDOUT_LIFETIME_S)


def _needs_refresh(row: dict, min_lifetime_s: float = _REFRESH_SKEW_S, stale_token: str | None = None) -> bool:
    if stale_token is not None and row.get("access_token") == stale_token:
        return True
    expires_at = row.get("expires_at")
    if expires_at is None:
        return True
    return _as_utc(expires_at) - datetime.now(UTC) <= timedelta(seconds=min_lifetime_s)


def _still_valid(row: dict, stale_token: str | None = None, min_usable_s: float = 0) -> bool:
    if stale_token is not None and row.get("access_token") == stale_token:
        return False
    expires_at = row.get("expires_at")
    return expires_at is not None and _as_utc(expires_at) - datetime.now(UTC) > timedelta(seconds=min_usable_s)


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
    min_lifetime_s = handout_lifetime_s()
    row = _checked(_repo().get(connection_key, user_id), user_id, connection_key)
    if _cooldown((connection_key, user_id), int(row["generation"])):
        raise SourceAccessRefusal("credential_expired", connection=connection_key, user_id=user_id)
    if not _needs_refresh(row, min_lifetime_s):
        return _token(row)
    return _token(_refresh_single_flight(user_id, connection_key, _Want(min_lifetime_s)))


def refreshed_access_token(
    user_id: str, connection_key: str, *, generation: int, stale_token: str
) -> tuple[str, datetime]:
    row = _refresh_single_flight(
        user_id,
        connection_key,
        _Want(
            _RENEWAL_MIN_LIFETIME_S,
            stale_token=stale_token,
            generation=generation,
            min_usable_s=_RENEWAL_MIN_LIFETIME_S,
        ),
    )
    expires_at = row.get("expires_at")
    if expires_at is None:
        expires_at = datetime.now(UTC) + timedelta(seconds=_FALLBACK_LIFETIME_S)
    return row["access_token"], _as_utc(expires_at)


class _Want:
    def __init__(
        self,
        min_lifetime_s: float,
        *,
        stale_token: str | None = None,
        generation: int | None = None,
        min_usable_s: float = 0,
    ):
        self.min_lifetime_s = min_lifetime_s
        self.stale_token = stale_token
        self.generation = generation
        self.min_usable_s = min_usable_s

    def needs_refresh(self, row: dict) -> bool:
        return _needs_refresh(row, self.min_lifetime_s, self.stale_token)

    def still_valid(self, row: dict) -> bool:
        return _still_valid(row, self.stale_token, self.min_usable_s)

    def waiter_floor_s(self) -> float:
        return min(self.min_lifetime_s, max(_REFRESH_SKEW_S, self.min_usable_s))


def _same_credential(row: dict, want: _Want, user_id: str, connection_key: str) -> dict:
    if want.generation is not None and int(row["generation"]) != want.generation:
        raise _unavailable(user_id, connection_key, "Your connection was replaced while this query ran. Run it again.")
    return row


def _decide_without_refresh(
    row: dict, key: tuple[str, str], user_id: str, connection_key: str, want: _Want
) -> dict | None:
    _same_credential(row, want, user_id, connection_key)
    if not want.needs_refresh(row):
        return row
    if not row.get("refresh_token"):
        if want.still_valid(row):
            return row
        raise SourceAccessRefusal("credential_expired", connection=connection_key, user_id=user_id)
    revoked = _cooldown(key, int(row["generation"]))
    if revoked:
        raise SourceAccessRefusal("credential_expired", connection=connection_key, user_id=user_id)
    if revoked is not None:
        if want.still_valid(row):
            return row
        raise _unavailable(
            user_id, connection_key, "A recent attempt to renew your connection failed. Retry in a minute."
        )
    return None


def _refresh_single_flight(user_id: str, connection_key: str, want: _Want) -> dict:
    key = (connection_key, user_id)
    repo = _repo()
    lock = _lock_for(key)
    if not lock.acquire(timeout=_lock_wait_s()):
        raise _unavailable(user_id, connection_key)
    try:
        row = _checked(repo.get(connection_key, user_id), user_id, connection_key)
        decided = _decide_without_refresh(row, key, user_id, connection_key, want)
        if decided is not None:
            return decided

        lease_name = f"source_cred_refresh:{connection_key}:{user_id}"
        holder_id = default_holder_id()
        ttl_s = _lease_ttl_s()
        try:
            acquired = coordination().lease_acquire(lease_name, holder_id, ttl_s=ttl_s)
        except CoordinationUnavailable:
            acquired = True

        if not acquired:
            return _await_other_refresh(repo, user_id, connection_key, want)

        try:
            row = _checked(repo.get(connection_key, user_id), user_id, connection_key)
            decided = _decide_without_refresh(row, key, user_id, connection_key, want)
            if decided is not None:
                return decided
            with _LeaseRenewal(lease_name, holder_id, ttl_s):
                return _refresh(repo, row, key, user_id, connection_key, want)
        finally:
            try:
                coordination().lease_release(lease_name, holder_id)
            except CoordinationUnavailable:
                pass
    finally:
        lock.release()


def _await_other_refresh(repo: Any, user_id: str, connection_key: str, want: _Want) -> dict:
    row: dict = {}
    deadline = time.monotonic() + _lease_wait_budget_s()
    interval = _LEASE_POLL_INTERVAL_S
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(interval, remaining))
        interval = min(interval * 2, _LEASE_POLL_MAX_INTERVAL_S)
        row = _same_credential(
            _checked(repo.get(connection_key, user_id), user_id, connection_key), want, user_id, connection_key
        )
        if not _needs_refresh(row, want.waiter_floor_s(), want.stale_token):
            return row
    if want.still_valid(row):
        return row
    raise _unavailable(user_id, connection_key, "Your connection is being renewed. Retry in a moment.")


def _audit_failure(user_id: str, connection_key: str, generation: int, error: str) -> None:
    log_safe(
        user_id=user_id,
        action=AUDIT_REFRESH_FAILED,
        resource=f"source_credential:{connection_key}",
        params={"connection": connection_key, "error": error, "generation": generation},
        result="error",
    )


def invalidate_access_token(
    user_id: str, connection_key: str, *, generation: int, rejected_token: str, error: str
) -> None:
    logger.warning(
        "source rejected the delegated access token for connection=%s user=%s (%s); renewing it on next use",
        connection_key,
        user_id,
        error,
    )
    try:
        invalidated = bool(
            _repo().invalidate_access_token(
                connection_key, user_id, expected_generation=generation, rejected_token=rejected_token
            )
        )
    except Exception:
        logger.exception("could not invalidate source access token for connection=%s user=%s", connection_key, user_id)
        invalidated = False
    log_safe(
        user_id=user_id,
        action=AUDIT_CREDENTIAL_REJECTED,
        resource=f"source_credential:{connection_key}",
        params={"connection": connection_key, "error": error, "generation": generation, "invalidated": invalidated},
        result="error",
    )


def _refresh(repo: Any, row: dict, key: tuple[str, str], user_id: str, connection_key: str, want: _Want) -> dict:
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
            return _after_lost_race(repo, user_id, connection_key, want)
        kind = "transport" if isinstance(exc, OAuthTransportError) else "token_error"
        return _after_transient_failure(row, user_id, connection_key, generation, kind, exc, want)
    except Exception as exc:  # noqa: BLE001
        _start_cooldown(key, generation)
        return _after_transient_failure(row, user_id, connection_key, generation, "error", exc, want)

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
        return {**row, "access_token": token_set.access_token, "expires_at": expires_at}
    return _after_lost_race(repo, user_id, connection_key, want)


def _after_transient_failure(
    row: dict, user_id: str, connection_key: str, generation: int, kind: str, exc: BaseException, want: _Want
) -> dict:
    _audit_failure(user_id, connection_key, generation, kind)
    logger.warning(
        "source credential refresh failed for connection=%s user=%s (%s: %s); backing off %.0fs",
        connection_key,
        user_id,
        kind,
        type(exc).__name__,
        _COOLDOWN_S,
    )
    if want.still_valid(row):
        return row
    raise _unavailable(user_id, connection_key) from exc


def _after_lost_race(repo: Any, user_id: str, connection_key: str, want: _Want) -> dict:
    row = _same_credential(
        _checked(repo.get(connection_key, user_id), user_id, connection_key), want, user_id, connection_key
    )
    if not want.needs_refresh(row) or want.still_valid(row):
        return row
    raise _unavailable(user_id, connection_key, "Your connection changed while it was being renewed. Retry.")
