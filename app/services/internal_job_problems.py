from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

SOURCE_PREFIX = "internal-job"
PROBLEM_KEY = "failing"
DETAIL_MAX = 300
DOC_URL = "/documentation/admin-internal-job-alerts"
MEMORY_URL = "/admin/improvement/health"
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")
_NEUTRAL_STATUSES = frozenset({"skipped", "busy"})
_FAILED_GRAPH_KINDS = frozenset({"error", "partial", "stopped_large_delete"})
_DEFERRED_PREFIX = "deferred:"


@dataclass(frozen=True)
class WatchedJob:
    label: str
    url: str
    counters: Mapping[str, str] = field(default_factory=dict)


WATCHED: dict[str, WatchedJob] = {
    "knowledge-packaging": WatchedJob("Knowledge packaging", DOC_URL),
    "knowledge-digests": WatchedJob("Knowledge digests", DOC_URL),
    "corporate-memory-improve": WatchedJob(
        "Memory improvement", MEMORY_URL, {"failed_conversations": "conversations could not be processed"}
    ),
    "corporate-memory-check": WatchedJob("Memory checks", MEMORY_URL, {"failed": "proposal checks could not run"}),
    "corporate-memory-recheck": WatchedJob(
        "Memory rechecks", MEMORY_URL, {"check_draft_errors": "checks could not be drafted"}
    ),
    "memory-question-asks": WatchedJob("Memory questions to people", MEMORY_URL),
    "knowledge-repository-relabel-sweep": WatchedJob("Knowledge repository relabel sweep", DOC_URL),
    "corpus-chunks-embed": WatchedJob("Collection embedding backfill", DOC_URL),
    "graph-record-reconcile": WatchedJob("Knowledge graph record reconcile", DOC_URL),
    "document-source-sync": WatchedJob("Document source sync", "/admin/data-sources"),
}


def source_for(kind: str) -> str:
    return f"{SOURCE_PREFIX}:{kind}"


def _detail(text: str) -> str:
    folded = " ".join(_CONTROL.sub(" ", text).split())
    return folded[: DETAIL_MAX - 1] + "…" if len(folded) > DETAIL_MAX else folded


def _named(entry: Any, name_keys: tuple[str, ...], text_key: str) -> str:
    if not isinstance(entry, Mapping):
        return str(entry)
    name = next((entry.get(k) for k in name_keys if entry.get(k)), None)
    text = entry.get(text_key)
    return f"{name}: {text}" if name else str(text)


def _listed(result: Mapping[str, Any], key: str) -> list[Any]:
    value = result.get(key)
    return list(value) if isinstance(value, list) else []


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def run_failures(kind: str, result: Mapping[str, Any]) -> list[str]:
    errors = _listed(result, "errors")
    failures = [_named(e, ("corpus_id", "slug"), "error") for e in errors]
    if kind == "knowledge-digests":
        named = {e.get("slug") for e in errors if isinstance(e, Mapping)}
        failures += [
            _named(s, ("slug",), "reason")
            for s in _listed(result, "stale")
            if "*" not in named
            and not (isinstance(s, Mapping) and s.get("slug") in named)
            and not (isinstance(s, Mapping) and str(s.get("reason") or "").startswith(_DEFERRED_PREFIX))
        ]
    if kind == "graph-record-reconcile":
        failures += [
            f"{report.get('kind')}: {report.get('status')}"
            for report in _listed(result, "kinds")
            if isinstance(report, Mapping) and report.get("status") in _FAILED_GRAPH_KINDS
        ]
    watched = WATCHED.get(kind)
    for counter, meaning in (watched.counters if watched else {}).items():
        if n := _count(result.get(counter)):
            failures.append(f"{n} {meaning}")
    return failures


def _deferred_work(kind: str, result: Mapping[str, Any]) -> bool:
    if kind != "knowledge-digests":
        return False
    return any(
        isinstance(s, Mapping) and str(s.get("reason") or "").startswith(_DEFERRED_PREFIX)
        for s in _listed(result, "stale")
    )


def outcome_problems(kind: str, result: Any = None, error: str | None = None) -> list[Any] | None:
    from app.services.service_problems import Problem

    if error is not None:
        return [Problem(PROBLEM_KEY, "The last run failed", _detail(error) or None)]
    if not isinstance(result, Mapping):
        return []
    if result.get("status") in _NEUTRAL_STATUSES or result.get("skipped") == "lock_held":
        return None
    failures = run_failures(kind, result)
    if not failures:
        return None if _deferred_work(kind, result) else []
    count = len(failures)
    title = f"The last run finished with {count} error{'s' if count != 1 else ''}"
    return [Problem(PROBLEM_KEY, title, _detail("; ".join(failures)) or None)]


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
        problems = outcome_problems(kind, result, error)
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
