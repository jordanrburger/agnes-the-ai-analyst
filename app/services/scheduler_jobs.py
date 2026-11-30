from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from src.scheduler_catalog import AREAS, job_kind, row_info
from src.scheduler_outcomes import classify

logger = logging.getLogger(__name__)

STATUS_FILE = "scheduler_status.json"
LAST_RUN_FILE = "scheduler_last_run.json"
STALE_AFTER = timedelta(minutes=5)
UNCLAIMED_AFTER = timedelta(hours=1)


def _state_dir() -> Path:
    from app.utils import get_data_dir

    return get_data_dir() / "state"


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        if not path.exists():
            return None
        value = json.loads(path.read_text())
    except Exception:
        logger.warning("scheduler jobs: could not read %s", path, exc_info=True)
        return None
    return value if isinstance(value, dict) else None


def _moment(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _call(entry: Any) -> dict[str, Any] | None:
    if not isinstance(entry, Mapping):
        return None
    at = _moment(entry.get("at"))
    if at is None:
        return None
    error = entry.get("error") if isinstance(entry.get("error"), str) else None
    state = classify(entry.get("ok"), entry.get("status"), error)
    if state == "busy":
        state = "ok"
    return {"state": state, "at": at, "error": error if state == "failed" else None, "source": "scheduler"}


def _failure(entry: Any) -> dict[str, Any] | None:
    call = _call(entry)
    return call if call and call["state"] == "failed" else None


def _job(entry: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not entry:
        return None
    at = _moment(entry.get("finished_at"))
    if at is None:
        return None
    failed = entry.get("status") == "failed"
    result = entry.get("result") if isinstance(entry.get("result"), Mapping) else {}
    switched_off = not failed and bool(result.get("switched_off"))
    return {
        "state": "failed" if failed else "off" if switched_off else "ok",
        "at": at,
        "error": entry.get("error") if failed else None,
        "source": "job",
        "job_id": entry.get("id"),
    }


def _newest(*candidates: dict[str, Any] | None) -> dict[str, Any] | None:
    present = [c for c in candidates if c is not None]
    return max(present, key=lambda c: c["at"]) if present else None


def _job_history(kinds: list[str]) -> dict[str, dict[str, Any]]:
    if not kinds:
        return {}
    try:
        from src.repositories import jobs_repo

        return jobs_repo().latest_finished_by_kind(kinds)
    except Exception:
        logger.warning("scheduler jobs: could not read the job history", exc_info=True)
        return {}


def _unclaimed(kinds: list[str], now: datetime) -> dict[str, dict[str, Any]]:
    if not kinds:
        return {}
    try:
        from src.repositories import jobs_repo

        due = jobs_repo().oldest_due_queued_by_kind(kinds)
    except Exception:
        logger.warning("scheduler jobs: could not read the queued jobs", exc_info=True)
        return {}
    waiting: dict[str, dict[str, Any]] = {}
    for kind, value in due.items():
        since = _moment(value)
        if since is not None and now - since > UNCLAIMED_AFTER:
            waiting[kind] = {
                "state": "failed",
                "at": since,
                "error": f"queued since {since.isoformat(timespec='seconds')} and no worker has picked it up",
                "source": "job",
            }
    return waiting


def _open_problems(user_id: str | None, kinds: list[str]) -> dict[str, dict[str, Any]]:
    if not kinds:
        return {}
    try:
        from src.repositories import use_pg

        if not use_pg():
            return {}
        from app.services.internal_job_problems import source_for
        from app.services.service_problems import KIND, TARGET_TYPE
        from src.repositories import notifications_inbox_repo

        inbox = notifications_inbox_repo()
        wanted = {source_for(kind): kind for kind in kinds}
        found: dict[str, dict[str, Any]] = {}
        for row in inbox.open_target_rows(KIND, TARGET_TYPE):
            kind = wanted.get(str(row.get("target_id") or ""))
            if kind is None or kind in found:
                continue
            found[kind] = {"title": row.get("title") or "", "body": row.get("body"), "url": None}
        for kind, problem in found.items():
            if not user_id:
                continue
            own = inbox.open_for_target(user_id, KIND, TARGET_TYPE, source_for(kind))
            if own:
                problem["url"] = f"/inbox?item={own[0]['id']}"
        return found
    except Exception:
        logger.warning("scheduler jobs: could not read the open service problems", exc_info=True)
        return {}


def scheduler_jobs(user_id: str | None, *, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    state = _state_dir()
    status = _read_json(state / STATUS_FILE) or {}
    last_runs = _read_json(state / LAST_RUN_FILE) or {}
    seen_at = _moment(status.get("seen_at"))
    raw_rows = [r for r in status.get("rows") or [] if isinstance(r, Mapping) and isinstance(r.get("name"), str)]
    outcomes = status.get("outcomes") if isinstance(status.get("outcomes"), Mapping) else {}
    failures = status.get("failures") if isinstance(status.get("failures"), Mapping) else {}

    kinds_by_row = {
        str(r["name"]): job_kind(str(r["name"]), r.get("kind") if isinstance(r.get("kind"), str) else None)
        for r in raw_rows
    }
    kinds = sorted({k for k in kinds_by_row.values() if k})
    history = _job_history(kinds)
    unclaimed = _unclaimed(kinds, now)
    from app.services.internal_job_problems import WATCHED

    watched = sorted({k for k in (*kinds, *kinds_by_row) if k in WATCHED})
    problems = _open_problems(user_id, watched)

    rows: list[dict[str, Any]] = []
    for raw in raw_rows:
        name = str(raw["name"])
        info = row_info(name)
        kind = kinds_by_row.get(name)
        jobs = history.get(kind or "", {})
        call = _call(outcomes.get(name))
        call_failure = _failure(failures.get(name))
        if kind:
            waiting = unclaimed.get(kind)
            last_result = waiting or _newest(
                _job(jobs.get("last")), call if call and call["state"] == "failed" else None
            )
            last_failure = waiting or _newest(_job(jobs.get("failed")), call_failure)
        else:
            last_result = call
            last_failure = call_failure
        problem = problems.get(kind or "") or problems.get(name)
        rows.append(
            {
                "name": name,
                "label": info.label,
                "area": info.area,
                "schedule": str(raw.get("schedule") or ""),
                "kind": kind,
                "last_run_at": call["at"] if call else _moment(last_runs.get(name)),
                "last_result": last_result,
                "last_failure": last_failure,
                "problem": problem,
            }
        )
    order = {area: i for i, area in enumerate(AREAS)}
    rows.sort(key=lambda r: (order.get(r["area"], len(AREAS)), r["label"].lower()))
    return {
        "reported": bool(status),
        "seen_at": seen_at,
        "stale": seen_at is None or now - seen_at > STALE_AFTER,
        "rows": rows,
    }
