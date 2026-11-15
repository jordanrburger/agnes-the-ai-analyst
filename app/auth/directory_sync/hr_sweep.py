from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from app.auth.directory_sync import retry
from src.directory.sources.hr import (
    HR_KINDS,
    HrError,
    HrListing,
    HrRow,
    HrSettings,
    hr_settings,
    hr_source_names,
    secret_name,
)
from src.directory.sync import directory_sync_enabled

logger = logging.getLogger(__name__)

RUN_BUDGET_SECONDS = 1500.0
SLEEP: Callable[[float], None] = time.sleep
TEST_ROWS = 5


def _sleep(seconds: float) -> None:
    SLEEP(seconds)


def _audit(action: str, resource: str, params: dict[str, Any]) -> None:
    from src.audit_helpers import log_safe

    log_safe(user_id=None, action=action, resource=resource, params=params, result="success", client_kind="system")


def _tally(name: str) -> dict[str, Any]:
    from app.auth.directory_sync.resync import _empty_tally

    return _empty_tally(name, skipped=False)


def _secret(name: str) -> str:
    from src.repositories import system_secrets_repo

    value = system_secrets_repo().get(secret_name(name))
    if not value:
        raise HrError("secret_missing", "The secret for this source has not been set.")
    return value


def _lister(kind: str):
    if kind == "hris:workday":
        from src.directory.sources import workday

        return workday.list_workers
    from src.directory.sources import personio

    return personio.list_people


def listing(
    settings: HrSettings, cursor: str | None, *, force_full: bool, deadline: float, limit: int | None = None
) -> HrListing:
    if settings.base_url_invalid:
        raise HrError("bad_base_url", "base_url must be an https:// address without credentials.")
    extra: dict[str, Any] = {}
    if settings.kind == "hris:personio" and not force_full and cursor and limit is None:
        from src.repositories import directory_hr_repo

        extra["known"] = directory_hr_repo().stored_keys(settings.name)
    return _lister(settings.kind)(
        settings,
        _secret(settings.name),
        cursor,
        force_full=force_full,
        deadline=deadline,
        sleep=_sleep,
        limit=limit,
        **extra,
    )


def due(settings: HrSettings, header: dict[str, Any] | None, now: datetime) -> bool:
    if header is None:
        return True
    if settings.kind == "hris:personio":
        hour, minute = (int(part) for part in settings.daily_check_at.split(":"))
        slot = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if slot > now:
            slot -= timedelta(days=1)
        checked, failed = header.get("last_check_at"), header.get("last_error_at")
        if failed is not None and (checked is None or failed > checked):
            return now - failed >= timedelta(minutes=settings.interval_minutes)
        return checked is None or checked < slot
    marks = [header.get("last_sweep_at"), header.get("last_error_at")]
    anchors = [m for m in marks if m is not None]
    return not anchors or now - max(anchors) >= timedelta(minutes=settings.interval_minutes)


def _record(name: str, error: HrError) -> None:
    from src.repositories import directory_hr_repo

    directory_hr_repo().record_error(name, code=error.code, missing_scope=error.missing_scope, detail=error.detail)


def sweep_source(name: str, *, force_full: bool = False, budget_seconds: float = RUN_BUDGET_SECONDS) -> dict[str, Any]:
    from src.repositories import directory_hr_repo

    settings = hr_settings(name)
    tally = _tally(name)
    if settings is None or settings.kind not in HR_KINDS:
        tally.update(skipped=True, message=f"{name!r} is not an HR source.")
        return tally
    repo = directory_hr_repo()
    header = repo.header(name)
    if header is None:
        repo.ensure_source(name, settings.kind)
        header = repo.header(name) or {}
    deadline = time.monotonic() + budget_seconds
    try:
        found = listing(settings, header.get("sync_cursor"), force_full=force_full, deadline=deadline)
        if found.full and not found.rows and (header.get("row_count") or 0) > 0:
            raise HrError("empty_listing", "The source listed nobody; the stored people were kept.")
        applied = repo.apply_rows(name, settings.kind, found.rows)
        finished = repo.finish(
            name,
            cursor=found.cursor,
            seen=applied["seen"] if found.full and found.complete else None,
        )
    except retry.OutOfTime as exc:
        tally.update(failed=1, message="Ran out of time reading the source; the next run starts again.")
        tally["timed_out"] = True
        _record(name, HrError(getattr(exc.cause, "code", "rate_limited"), getattr(exc.cause, "detail", None)))
        return tally
    except HrError as error:
        _record(name, error)
        tally.update(failed=1, blocked=1 if error.missing_scope else 0, missing_scope=error.missing_scope)
        tally["message"] = error.detail or error.code
        return tally
    except Exception:
        logger.warning("%s directory sweep failed", name, exc_info=True)
        _record(name, HrError("error"))
        tally.update(failed=1, message="The sweep failed; see the server log.")
        return tally
    departed = [*applied["departed"], *finished["departed"]]
    tally.update(
        read=applied["read"],
        updated=applied["updated"],
        unchanged=max(applied["read"] - applied["updated"] - applied["unmatched"], 0),
        gone=finished["gone"],
    )
    tally["created"] = applied["created"]
    tally["unmatched"] = applied["unmatched"]
    tally["departed"] = len(departed)
    tally["full"] = found.full
    for person_id in departed:
        _audit("directory.departure", f"directory_person:{person_id}", {"source": name})
    _audit(
        "directory.sweep",
        f"directory:{name}",
        {
            "source": name,
            "kind": settings.kind,
            "full": found.full,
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
    from src.repositories import directory_hr_repo

    if not directory_sync_enabled():
        return {"skipped": "directory_sync_off"}
    now = datetime.now(UTC)
    repo = directory_hr_repo()
    started = time.monotonic()
    results: dict[str, Any] = {}
    for name in hr_source_names():
        settings = hr_settings(name)
        if settings is None or settings.kind not in HR_KINDS:
            continue
        if not due(settings, repo.header(name), now):
            continue
        remaining = budget_seconds - (time.monotonic() - started)
        if remaining <= 0:
            break
        results[name] = sweep_source(name, budget_seconds=remaining)
    repo.purge_events()
    return results


def test_source(name: str, budget_seconds: float = 60.0) -> dict[str, Any]:
    settings = hr_settings(name)
    if settings is None or settings.kind not in HR_KINDS:
        raise HrError("not_configured", f"{name!r} is not an HR source.")
    found = listing(settings, None, force_full=True, deadline=time.monotonic() + budget_seconds, limit=TEST_ROWS)
    return {
        "ok": True,
        "people": [_sample(row) for row in found.rows[:TEST_ROWS]],
        "requests": found.requests,
    }


def _sample(row: HrRow) -> dict[str, Any]:
    return {
        "key": row.key,
        "name": row.name,
        "email": row.email,
        "title": row.title,
        "unit": list(row.unit_path) if row.unit_path else None,
        "status": row.status,
        "start_date": row.start_date.isoformat() if row.start_date else None,
        "end_date": row.end_date.isoformat() if row.end_date else None,
    }


def refresh_person(name: str, person_ref: str, *, budget_seconds: float = 45.0) -> dict[str, Any]:
    from src.directory.sources import personio
    from src.repositories import directory_hr_repo

    settings = hr_settings(name)
    tally = _tally(name)
    tally["read"] = 1
    if settings is None or settings.kind != "hris:personio":
        tally.update(skipped=True, message=f"{name!r} is not a Personio source.")
        return tally
    repo = directory_hr_repo()
    try:
        row = personio.read_person(
            settings, _secret(name), person_ref, deadline=time.monotonic() + budget_seconds, sleep=_sleep
        )
        if row is None:
            tally["gone"] = int(repo.mark_gone(name, person_ref))
            _audit(
                "directory.sweep",
                f"directory:{name}",
                {"source": name, "kind": "event", "read": 1, "gone": tally["gone"]},
            )
            return tally
        applied = repo.apply_rows(name, settings.kind, [row])
        finished = repo.finish(name, cursor=None, seen=None, check=False)
    except retry.OutOfTime as exc:
        tally.update(failed=1, message="Ran out of time waiting for the source.")
        _record(name, HrError(getattr(exc.cause, "code", "rate_limited"), getattr(exc.cause, "detail", None)))
        return tally
    except HrError as error:
        _record(name, error)
        tally.update(failed=1, blocked=1 if error.missing_scope else 0, missing_scope=error.missing_scope)
        tally["message"] = error.detail or error.code
        return tally
    tally["updated"] = applied["updated"]
    tally["unmatched"] = applied["unmatched"]
    tally["unchanged"] = 0 if applied["updated"] or applied["unmatched"] else 1
    for person_id in [*applied["departed"], *finished["departed"]]:
        _audit("directory.departure", f"directory_person:{person_id}", {"source": name})
    _audit(
        "directory.sweep",
        f"directory:{name}",
        {"source": name, "kind": "event", "read": 1, "updated": applied["updated"], "unmatched": applied["unmatched"]},
    )
    return tally
