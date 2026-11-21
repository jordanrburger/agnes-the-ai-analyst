from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from types import ModuleType
from typing import Any

from app.auth.directory_sync import permission, retry
from src.directory.sync import (
    PROVIDERS,
    ListedUser,
    Listing,
    ListingError,
    ProfileGone,
    directory_sync_enabled,
    source_for,
    source_settings,
)

logger = logging.getLogger(__name__)

RUN_BUDGET_SECONDS = 1500.0
SINGLE_BUDGET_SECONDS = 45.0
SLEEP: Callable[[float], None] = time.sleep


def _module(provider: str) -> ModuleType:
    if provider == "entra":
        from app.auth.group_sources import entra_people as module
    elif provider == "okta":
        from app.auth.group_sources import okta_people as module
    else:
        from app.auth.group_sources import google_people as module
    return module


def _sleep(seconds: float) -> None:
    SLEEP(seconds)


def _audit(action: str, resource: str, params: dict[str, Any]) -> None:
    from src.audit_helpers import log_safe

    log_safe(user_id=None, action=action, resource=resource, params=params, result="success", client_kind="system")


def due(provider: str, header: dict[str, Any] | None, now: datetime) -> bool:
    interval = timedelta(minutes=source_settings(provider).interval_minutes)
    marks = [header.get(key) for key in ("last_sweep_at", "last_error_at")] if header else []
    anchors = [m for m in marks if m is not None]
    return not anchors or now - max(anchors) >= interval


def _tally(provider: str, *, skipped: bool) -> dict[str, Any]:
    from app.auth.directory_sync.resync import _empty_tally

    return _empty_tally(provider, skipped=skipped)


def _record_error(provider: str, error: ListingError) -> None:
    from src.repositories import directory_repo

    directory_repo().record_sync_error(source_for(provider), code=error.code, detail=error.detail)
    permission.note_refusal(provider, error)


def _announce_departures(source: str, people: list[str]) -> None:
    for person_id in people:
        _audit("directory.departure", f"directory_person:{person_id}", {"source": source})


def sweep_provider(
    provider: str, *, force_full: bool = False, budget_seconds: float = RUN_BUDGET_SECONDS
) -> dict[str, Any]:
    from src.repositories import directory_repo

    source = source_for(provider)
    repo = directory_repo()
    with repo.sweep_lock(source) as acquired:
        if not acquired:
            busy = _tally(provider, skipped=True)
            busy["message"] = "A sweep of this provider is already running."
            return busy
        return _sweep_locked(provider, source, repo, force_full=force_full, budget_seconds=budget_seconds)


def _sweep_locked(provider: str, source: str, repo: Any, *, force_full: bool, budget_seconds: float) -> dict[str, Any]:
    settings = source_settings(provider)
    tally = _tally(provider, skipped=False)
    if settings.base_url_invalid:
        error = ListingError("bad_base_url", None, "base_url must be an https:// address without credentials.")
        _record_error(provider, error)
        tally.update(failed=1, message=error.detail)
        return tally
    header = (repo.sync_state().get(source)) or {}
    deadline = time.monotonic() + budget_seconds
    try:
        listing: Listing = _module(provider).list_users(
            header.get("sync_cursor"), force_full=force_full, deadline=deadline, sleep=_sleep
        )
        if listing.full and not listing.users and (header.get("counts") or {}).get("people", 0) > 0:
            raise ListingError("empty_listing", None, "The provider listed nobody; the stored people were kept.")
        applied = repo.apply_listed(source, listing.users)
        finished = repo.finish_sweep(
            source,
            cursor=listing.cursor,
            seen=applied["seen"] if listing.full and listing.complete else None,
        )
    except retry.OutOfTime as exc:
        tally.update(failed=1, message="Ran out of time waiting for the provider; the next run continues.")
        tally["timed_out"] = True
        _record_error(
            provider, ListingError(getattr(exc.cause, "code", "rate_limited"), None, getattr(exc.cause, "detail", None))
        )
        return tally
    except ListingError as error:
        _record_error(provider, error)
        tally.update(
            failed=1, blocked=1 if error.missing_scope else 0, missing_scope=error.missing_scope, error=error.code
        )
        tally["message"] = error.detail or error.code
        return tally
    except Exception:
        logger.warning("%s directory sweep failed", provider, exc_info=True)
        _record_error(provider, ListingError("error"))
        tally.update(failed=1, message="The sweep failed; see the server log.")
        return tally
    if listing.refusal is not None:
        permission.note_refusal(provider, listing.refusal)
    else:
        permission.note_missing_permission(provider, None)
    permission.note_person_error(provider, None)
    departed = [*applied["departed"], *finished["departed"]]
    tally.update(
        read=applied["read"],
        updated=applied["updated"],
        unchanged=max(applied["read"] - applied["updated"] - applied["unmatched"], 0),
        gone=finished["gone"],
    )
    tally["created"] = applied["created"]
    tally["unmatched"] = applied["unmatched"]
    tally["renamed"] = applied["renamed"]
    tally["departed"] = len(departed)
    tally["full"] = listing.full
    _announce_departures(source, departed)
    _audit(
        "directory.sweep",
        f"directory:{source}",
        {
            "source": source,
            "full": listing.full,
            "read": tally["read"],
            "updated": tally["updated"],
            "created": tally["created"],
            "unmatched": tally["unmatched"],
            "departed": tally["departed"],
            "gone": tally["gone"],
        },
    )
    return tally


def run_due(*, budget_seconds: float = RUN_BUDGET_SECONDS) -> dict[str, Any]:
    from app.auth.directory_sync.resync import provider_configured
    from src.repositories import directory_repo

    directory_repo().expire_departures()
    if not directory_sync_enabled():
        return {"skipped": "directory_sync_off"}
    now = datetime.now(UTC)
    state = directory_repo().sync_state()
    started = time.monotonic()
    results: dict[str, Any] = {}
    for provider in PROVIDERS:
        if not provider_configured(provider):
            continue
        if not due(provider, state.get(source_for(provider)), now):
            continue
        remaining = budget_seconds - (time.monotonic() - started)
        if remaining <= 0:
            break
        results[provider] = sweep_provider(provider, budget_seconds=remaining)
    return {"providers": results}


def write_one(provider: str, listed: ListedUser, *, read_at: datetime | None = None) -> dict[str, Any]:
    from src.repositories import directory_repo

    source = source_for(provider)
    written = directory_repo().write_person(source, listed, read_at=read_at)
    tally = _tally(provider, skipped=False)
    tally["read"] = 1
    tally["updated"] = written["updated"]
    tally["unchanged"] = 0 if written["updated"] or written["unmatched"] else 1
    tally["unmatched"] = written["unmatched"]
    tally["superseded"] = written["superseded"]
    _announce_departures(source, written["departed"])
    return tally


def read_one(provider: str, email: str) -> dict[str, Any]:
    from src.repositories import directory_repo

    tally = _tally(provider, skipped=False)
    tally["read"] = 1
    try:
        found = _module(provider).read_person(email, directory_repo().sync_external_id(source_for(provider), email))
    except ListingError as error:
        permission.note_person_read_error(provider, error)
        tally.update(
            failed=1, blocked=1 if error.missing_scope else 0, missing_scope=error.missing_scope, error=error.code
        )
        tally["message"] = error.detail or error.code
        return tally
    if isinstance(found, ProfileGone):
        marked = directory_repo().mark_account_gone(source_for(provider), email)
        tally["gone"] = 1
        tally["message"] = (
            "The provider no longer has this person; they are marked as having left."
            if marked
            else "The provider no longer has this person, and there was nothing stored from it."
        )
        return tally
    tally = write_one(provider, found)
    permission.note_person_read_ok(provider)
    return tally
