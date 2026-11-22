from __future__ import annotations

import unicodedata
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

from app.instance_config import get_session_analysis_config
from src.audit_helpers import log_safe
from src.repositories import RequiresPostgresBackend, cant_answer_reports_repo, session_facets_repo
from src.repositories.cant_answer_reports_pg import (
    CHAT_SESSION,
    SESSION_ANALYSIS_OPENER,
    SESSION_ANALYSIS_SURFACE,
    normalise_key,
)

WINDOW_DAYS = 7
PER_RUN = 20
PER_DAY = 50
PER_USER_PER_WEEK = 3
QUESTION_CHARS = 500
WHAT_CHARS = 120
LAPTOP_SOURCE = "analyst"
DATA_TOOLS: frozenset[str] = frozenset(
    {
        "catalog",
        "schema",
        "describe",
        "query",
        "semantic_model_search",
        "get_semantic_context",
        "metrics_list",
        "metric_get",
    }
)
DATA_TOOL_SERVERS: frozenset[str] = frozenset({"agnes", "agnes_server"})


def _agnes_server(server: str) -> bool:
    return any(server == base or server.startswith(f"{base}-") for base in DATA_TOOL_SERVERS)


def data_tool(name: str) -> bool:
    if not name.startswith("mcp__"):
        return False
    server, _, tool = name.removeprefix("mcp__").partition("__")
    return _agnes_server(server) and tool in DATA_TOOLS


def _clean(text: Any, limit: int) -> str:
    collapsed = " ".join(str(text or "").split())
    return "".join(ch for ch in collapsed if unicodedata.category(ch)[0] != "C")[:limit].strip()


def exclusion(row: dict[str, Any]) -> str | None:
    if row.get("private"):
        return "private"
    if row.get("started_by") != "person":
        return "not_started_by_person"
    if not row.get("user_id") or not row.get("known_user"):
        return "no_person"
    if row.get("failure_signatures"):
        return "platform_code"
    used = [str(name) for name in row.get("tools_used") or [] if data_tool(str(name))]
    if not used:
        return "no_data_tool"
    errors = row.get("tool_error_count_by_name") or {}
    if any(errors.get(name) for name in used):
        return "data_tool_errored"
    if not _clean(row.get("task_label"), WHAT_CHARS) or not _clean(row.get("task_summary"), QUESTION_CHARS):
        return "no_label"
    return None


def report_for(row: dict[str, Any]) -> dict[str, Any]:
    question = _clean(row["task_summary"], QUESTION_CHARS)
    what = _clean(row["task_label"], WHAT_CHARS)
    return {
        "user_id": row["user_id"],
        "agent_id": None,
        "credential": "system",
        "surface": SESSION_ANALYSIS_SURFACE,
        "session_kind": CHAT_SESSION if row["source"] == "chat" else str(row.get("client") or LAPTOP_SOURCE),
        "session_id": row["thread_id"],
        "missing": "data",
        "question": question,
        "question_key": normalise_key(question),
        "what": what,
        "request_key": normalise_key(what),
        "detail": "",
        "table_ids": [],
        "connector": None,
        "sources": [],
    }


def _enabled() -> bool:
    from app.api.cant_answer import enabled

    return get_session_analysis_config() is not None and enabled()


def run(*, now: datetime | None = None) -> dict[str, Any]:
    if not _enabled():
        return {"status": "skipped", "reason": "disabled"}
    try:
        facets = session_facets_repo()
        reports = cant_answer_reports_repo()
    except RequiresPostgresBackend:
        return {"status": "skipped", "reason": "requires_postgres_backend"}

    with reports.exclusive_session_analysis_run() as acquired:
        if not acquired:
            return {"status": "skipped", "reason": "already_running"}
        now = now or datetime.now(UTC)
        candidates = facets.data_gap_candidates(now - timedelta(days=WINDOW_DAYS))
        counts: Counter[str] = Counter()
        for row in candidates:
            reason = exclusion(row)
            if reason is not None:
                counts[reason] += 1
                continue
            if counts["opened"] + counts["joined"] >= PER_RUN:
                counts["over_run_cap"] += 1
                continue
            outcome, filed = reports.file_found(
                report_for(row),
                ended_at=row.get("ended_at"),
                day_since=now - timedelta(days=1),
                per_day=PER_DAY,
                user_since=now - timedelta(days=WINDOW_DAYS),
                per_user=PER_USER_PER_WEEK,
            )
            counts[outcome] += 1
            if filed is not None:
                log_safe(
                    user_id=SESSION_ANALYSIS_OPENER,
                    action="session_analysis.data_request.filed",
                    resource=f"cant_answer_report:{filed['id']}",
                    params={"data_request": filed["destination_id"], "outcome": outcome},
                    client_kind="system",
                )
    if counts["opened"] or counts["joined"]:
        from app.services.admin_queue_notify import refresh_waiting_counts

        refresh_waiting_counts()
    return {"status": "ok", "candidates": len(candidates), **{key: counts[key] for key in sorted(counts)}}
