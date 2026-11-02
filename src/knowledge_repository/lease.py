from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa

from src.knowledge_repository import settings
from src.knowledge_repository.reader import RepositoryReader
from src.knowledge_repository.receive import BUSY, LEASE_LOST, LEASE_NOT_HELD
from src.knowledge_repository.service import RepositoryRefusal

HOLDER_KINDS = ("laptop", "agnes")
TOKEN_HEADER = "X-Agnes-Lease-Token"
GENERATION_HEADER = "X-Agnes-Lease-Generation"

LEASE_HELD = "repository_lease_held"
REPOSITORY_NOT_FOUND = "knowledge_repository_not_found"
RESERVED_HOLDER = "reserved_lease_holder"
SERVER_HOLDER_PREFIX = "agnes:"
_RUN_ID_PREFIX = "run_"

_TOKEN_PREFIX = "kprl_"
_LOCK_NOT_AVAILABLE = "55P03"


class LeaseHeld(RepositoryRefusal):
    def __init__(self, holder: dict[str, Any]) -> None:
        super().__init__(LEASE_HELD, 409, "Another place holds the writer lease of this repository")
        self.holder = holder


@dataclass(frozen=True)
class Grant:
    token: str
    state: dict[str, Any]
    renewed: bool
    took_over: bool


def _leases() -> Any:
    from src.repositories import knowledge_repository_leases_repo

    return knowledge_repository_leases_repo()


def _now() -> datetime:
    return datetime.now(UTC)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _run_ended(holder_ref: str | None) -> bool:
    if not holder_ref or not holder_ref.startswith(SERVER_HOLDER_PREFIX + _RUN_ID_PREFIX):
        return False
    from src.agent_runs import TERMINAL_STATUSES
    from src.repositories import agent_runs_repo

    run = agent_runs_repo().get(holder_ref.removeprefix(SERVER_HOLDER_PREFIX))
    return run is None or run.get("status") in TERMINAL_STATUSES


def _active(lease: dict | None, now: datetime) -> bool:
    if not (lease and lease.get("token_hash") and lease.get("expires_at") and lease["expires_at"] > now):
        return False
    return not (lease.get("holder_kind") == "agnes" and _run_ended(lease.get("holder_ref")))


def _matches(lease: dict | None, token: str | None) -> bool:
    if not lease or not token or not lease.get("token_hash"):
        return False
    return hmac.compare_digest(str(lease["token_hash"]), _hash(token))


def _not_found() -> RepositoryRefusal:
    return RepositoryRefusal(REPOSITORY_NOT_FOUND, 404, "You have no Personal Knowledge Repository")


def _lost() -> RepositoryRefusal:
    return RepositoryRefusal(
        LEASE_LOST, 409, "This lease is no longer the current one: it expired, was released or was taken over"
    )


def _busy() -> RepositoryRefusal:
    return RepositoryRefusal(BUSY, 409, "A write to this repository is running; try again")


def _is_lock_timeout(exc: sa.exc.OperationalError) -> bool:
    return getattr(getattr(exc, "orig", None), "pgcode", None) == _LOCK_NOT_AVAILABLE


def _state(enforced_at: datetime | None, lease: dict | None, now: datetime) -> dict[str, Any]:
    held = _active(lease, now)
    lease = lease or {}
    present = bool(lease.get("holder_kind"))
    return {
        "held": held,
        "expired": present and not held,
        "holder_kind": lease.get("holder_kind") if present else None,
        "holder_ref": lease.get("holder_ref") if present else None,
        "holder_label": lease.get("holder_label") if present else None,
        "generation": int(lease.get("generation") or 0),
        "acquired_at": lease.get("acquired_at") if present else None,
        "expires_at": lease.get("expires_at") if present else None,
        "enforced": enforced_at is not None,
        "enforced_at": enforced_at,
    }


def _locked(user_id: str):
    return _leases().locked(reader=RepositoryReader.owner(user_id))


def status(user_id: str) -> dict[str, Any]:
    row = _leases().get(reader=RepositoryReader.owner(user_id))
    if row is None:
        raise _not_found()
    lease = {**row, "token_hash": "present" if row.get("has_token") else None}
    return _state(row["lease_enforced_at"], lease, _now())


def acquire(user_id: str, *, holder_kind: str, holder_ref: str, holder_label: str) -> Grant:
    if holder_kind not in HOLDER_KINDS:
        raise RepositoryRefusal("invalid_lease_holder", 422, f"holder_kind is one of {', '.join(HOLDER_KINDS)}")
    if holder_ref.strip().lower().startswith(SERVER_HOLDER_PREFIX):
        raise RepositoryRefusal(
            RESERVED_HOLDER, 422, f"A holder_ref starting with {SERVER_HOLDER_PREFIX!r} is the server's own"
        )
    return _grant(user_id, holder_kind=holder_kind, holder_ref=holder_ref, holder_label=holder_label)


def hold_for_server(user_id: str, *, holder_ref: str, holder_label: str) -> dict[str, Any]:
    if not holder_ref.startswith(SERVER_HOLDER_PREFIX):
        raise ValueError("a server-held lease names its holder agnes:<run or session id>")
    return _grant(user_id, holder_kind="agnes", holder_ref=holder_ref, holder_label=holder_label).state


def release_for_server(user_id: str, *, holder_ref: str) -> bool:
    try:
        with _locked(user_id) as locked:
            if locked is None or locked.lease is None or locked.lease.get("holder_ref") != holder_ref:
                return False
            locked.clear(int(locked.lease.get("generation") or 0))
            return True
    except sa.exc.OperationalError as exc:
        if _is_lock_timeout(exc):
            raise _busy() from exc
        raise


def move_server_hold(user_id: str, *, from_ref: str, to_ref: str, holder_label: str) -> bool:
    if not to_ref.startswith(SERVER_HOLDER_PREFIX):
        raise ValueError("a server-held lease names its holder agnes:<run or session id>")
    try:
        with _locked(user_id) as locked:
            lease = locked.lease if locked is not None else None
            if lease is None or lease.get("holder_ref") != from_ref or not _active(lease, _now()):
                return False
            locked.write(
                holder_kind="agnes",
                holder_ref=to_ref,
                holder_label=holder_label,
                token_hash=str(lease["token_hash"]),
                generation=int(lease.get("generation") or 0),
                acquired_at=lease["acquired_at"],
                expires_at=_now() + settings.lease_ttl(),
            )
            return True
    except sa.exc.OperationalError as exc:
        if _is_lock_timeout(exc):
            raise _busy() from exc
        raise


def server_push_refusal(user_id: str, holder_ref: str) -> str | None:
    state = _leases().snapshot(reader=RepositoryReader.owner(user_id))
    if state is None:
        return REPOSITORY_NOT_FOUND
    _enforced_at, lease = state
    if not _active(lease, _now()) or lease is None or lease.get("holder_ref") != holder_ref:
        return LEASE_LOST
    return None


def _grant(user_id: str, *, holder_kind: str, holder_ref: str, holder_label: str) -> Grant:
    try:
        with _locked(user_id) as locked:
            if locked is None:
                raise _not_found()
            now = _now()
            lease = locked.lease
            active = _active(lease, now)
            if active and lease is not None and lease["holder_ref"] != holder_ref:
                raise LeaseHeld(
                    {
                        "holder_kind": lease["holder_kind"],
                        "holder_label": lease["holder_label"],
                        "expires_at": lease["expires_at"],
                    }
                )
            generation = int((lease or {}).get("generation") or 0)
            if not active:
                generation += 1
            acquired_at = lease["acquired_at"] if active and lease is not None else now
            token = _TOKEN_PREFIX + secrets.token_urlsafe(32)
            written = {
                "holder_kind": holder_kind,
                "holder_ref": holder_ref,
                "holder_label": holder_label,
                "token_hash": _hash(token),
                "generation": generation,
                "acquired_at": acquired_at,
                "expires_at": now + settings.lease_ttl(),
            }
            locked.write(**written)
            locked.enforce(now)
            enforced_at = locked.enforced_at or now
    except sa.exc.OperationalError as exc:
        if _is_lock_timeout(exc):
            raise _busy() from exc
        raise
    took_over = not active and bool(lease and lease.get("token_hash"))
    return Grant(token=token, state=_state(enforced_at, written, now), renewed=active, took_over=took_over)


def renew(user_id: str, token: str | None) -> dict[str, Any]:
    try:
        with _locked(user_id) as locked:
            if locked is None:
                raise _not_found()
            now = _now()
            if not _active(locked.lease, now) or not _matches(locked.lease, token):
                raise _lost()
            expires_at = now + settings.lease_ttl()
            locked.extend(expires_at)
            lease = {**(locked.lease or {}), "expires_at": expires_at}
            return _state(locked.enforced_at, lease, now)
    except sa.exc.OperationalError as exc:
        if _is_lock_timeout(exc):
            raise _busy() from exc
        raise


def release(user_id: str, token: str | None, *, force: bool = False) -> dict[str, Any]:
    if not force and not token:
        raise RepositoryRefusal(
            "repository_lease_token_required",
            400,
            f"Send the lease token in the {TOKEN_HEADER} header, or force the release",
        )
    try:
        with _locked(user_id) as locked:
            if locked is None:
                raise _not_found()
            lease = locked.lease
            generation = int((lease or {}).get("generation") or 0)
            if force:
                if lease is not None:
                    locked.clear(generation + 1)
                    generation += 1
            elif _active(lease, _now()) and _matches(lease, token):
                locked.clear(generation)
            else:
                raise _lost()
            return _state(locked.enforced_at, {"generation": generation}, _now())
    except sa.exc.OperationalError as exc:
        if _is_lock_timeout(exc):
            raise _busy() from exc
        raise


def _generation(value: str | None) -> int | None:
    if value is None or not value.strip().isdigit():
        return None
    return int(value.strip())


def push_refusal(user_id: str, token: str | None, generation: str | None) -> str | None:
    state = _leases().snapshot(reader=RepositoryReader.owner(user_id))
    if state is None:
        return REPOSITORY_NOT_FOUND
    enforced_at, lease = state
    token = token.strip() if token else None
    if enforced_at is None and token is None:
        return None
    if token is None:
        return LEASE_NOT_HELD
    if not _active(lease, _now()) or not _matches(lease, token):
        return LEASE_LOST
    if lease is None or _generation(generation) != int(lease.get("generation") or 0):
        return LEASE_LOST
    return None
