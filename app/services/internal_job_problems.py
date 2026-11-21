from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

SOURCE_PREFIX = "internal-job"
FAILED = "failed"
RUN_ERRORS = "run_errors"
DETAIL_MAX = 300
DOC_URL = "/documentation/admin-internal-job-alerts"
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")
_NEUTRAL_STATUSES = frozenset({"skipped", "busy"})


@dataclass(frozen=True)
class WatchedJob:
    label: str
    url: str


WATCHED: dict[str, WatchedJob] = {
    "knowledge-packaging": WatchedJob("Knowledge packaging", DOC_URL),
    "knowledge-digests": WatchedJob("Knowledge digests", "/admin/knowledge-digests"),
    "corporate-memory-improve": WatchedJob("Memory improvement", "/admin/improvement/health"),
    "corporate-memory-check": WatchedJob("Memory checks", "/admin/improvement/health"),
    "corporate-memory-recheck": WatchedJob("Memory rechecks", "/admin/improvement/health"),
    "memory-question-asks": WatchedJob("Memory questions to people", "/admin/improvement/questions"),
    "knowledge-repository-relabel-sweep": WatchedJob("Knowledge repository relabel sweep", DOC_URL),
    "corpus-chunks-embed": WatchedJob("Collection embedding backfill", DOC_URL),
    "graph-record-reconcile": WatchedJob("Knowledge graph record reconcile", DOC_URL),
}


def source_for(kind: str) -> str:
    return f"{SOURCE_PREFIX}:{kind}"


def _detail(text: str) -> str:
    folded = " ".join(_CONTROL.sub(" ", text).split())
    return folded[: DETAIL_MAX - 1] + "…" if len(folded) > DETAIL_MAX else folded


def _run_errors(result: Mapping[str, Any]) -> list[Any]:
    errors = result.get("errors")
    return list(errors) if isinstance(errors, list) else []


def _error_text(entry: Any) -> str:
    if isinstance(entry, Mapping):
        name = entry.get("corpus_id") or entry.get("slug")
        error = entry.get("error")
        return f"{name}: {error}" if name else str(error)
    return str(entry)


def outcome_problems(result: Any = None, error: str | None = None) -> list[Any] | None:
    from app.services.service_problems import Problem

    if error is not None:
        return [Problem(FAILED, "The last run failed", _detail(error) or None)]
    if isinstance(result, Mapping):
        if result.get("status") in _NEUTRAL_STATUSES or result.get("skipped") == "lock_held":
            return None
        errors = _run_errors(result)
        if errors:
            count = len(errors)
            title = f"The last run finished with {count} error{'s' if count != 1 else ''}"
            return [Problem(RUN_ERRORS, title, _detail(_error_text(errors[0])) or None)]
    return []


def _open_items(source: str) -> bool:
    from app.services.service_problems import EVENT_PREFIX, KIND
    from src.repositories import notifications_inbox_repo

    return bool(notifications_inbox_repo().open_by_event_prefix(KIND, f"{EVENT_PREFIX}{source}:"))


def report_outcome(kind: str, *, result: Any = None, error: str | None = None) -> None:
    watched = WATCHED.get(kind)
    if watched is None:
        return
    try:
        from src.repositories import use_pg

        if not use_pg():
            return
        problems = outcome_problems(result, error)
        if problems is None:
            return
        source = source_for(kind)
        if not problems and not _open_items(source):
            return
        from app.services.service_problems import report_problems

        report_problems(source, problems, complete=True, label=watched.label, url=watched.url)
    except Exception:
        logger.warning("internal job %s: its outcome could not be reported to the admins", kind, exc_info=True)


def report_job(job: Mapping[str, Any], *, result: Any = None, error: str | None = None) -> None:
    report_outcome(str(job.get("kind") or ""), result=result, error=error)
