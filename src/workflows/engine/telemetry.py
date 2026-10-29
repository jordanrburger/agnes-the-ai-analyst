from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

from src.observability import otel

logger = logging.getLogger(__name__)

STEP_SPAN = "workflow.step"
RUN_SPAN = "workflow.run"
ERROR_STATES = ("failed", "rejected")


def _enabled() -> bool:
    try:
        if not otel.is_enabled():
            return False
        from app.instance_config import get_agent_workflows_enabled

        return bool(get_agent_workflows_enabled())
    except Exception:
        logger.debug("workflow telemetry: could not tell whether export is on", exc_info=True)
        return False


def epoch_ns(moment: datetime) -> int:
    return int(moment.replace(microsecond=0).timestamp()) * 1_000_000_000 + moment.microsecond * 1000


def _window(row: Mapping[str, Any]) -> tuple[int, int]:
    end = epoch_ns(row["finished_at"])
    start = epoch_ns(row["started_at"]) if row["started_at"] is not None else end
    return min(start, end), end


def _common(row: Mapping[str, Any], start_ns: int, end_ns: int) -> dict[str, Any]:
    return {
        "agnes.workflow.artifact_id": row["artifact_id"],
        "agnes.workflow.version": row["version_number"],
        "agnes.workflow.root_run_id": row["root_run_id"],
        "agnes.workflow.parent_run_id": row["parent_run_id"],
        "agnes.workflow.depth": row["depth"],
        "agnes.workflow.trigger_kind": row["trigger_kind"],
        "agnes.workflow.mode": row["mode"],
        "agnes.workflow.state": row["state"],
        "agnes.workflow.duration_ms": (end_ns - start_ns) // 1_000_000,
    }


def emit_run(row: Mapping[str, Any]) -> None:
    start_ns, end_ns = _window(row)
    attrs = {
        "agnes.kind": "workflow_run",
        "agnes.workflow.run_id": row["id"],
        **_common(row, start_ns, end_ns),
    }
    otel.emit_finished_span(RUN_SPAN, attrs, start_ns=start_ns, end_ns=end_ns, error=row["state"] in ERROR_STATES)


def emit_step(row: Mapping[str, Any], link: tuple[str, str] | None = None) -> None:
    start_ns, end_ns = _window(row)
    attrs = {
        "agnes.kind": "workflow_step",
        "agnes.workflow.run_id": row["run_id"],
        "agnes.workflow.step_path": row["step_path"],
        "agnes.workflow.attempts": row["attempts"],
        **_common(row, start_ns, end_ns),
    }
    otel.emit_finished_span(
        STEP_SPAN, attrs, start_ns=start_ns, end_ns=end_ns, error=row["state"] in ERROR_STATES, link=link
    )


def _internal(step_path: str) -> bool:
    from src.workflows.engine.runs import INTERNAL_STEP_SUFFIXES, INTERNAL_STEPS

    return step_path in INTERNAL_STEPS or step_path.endswith(INTERNAL_STEP_SUFFIXES)


def _agent_link(agent_run_id: str | None) -> tuple[str, str] | None:
    if not agent_run_id:
        return None
    try:
        from src.repositories import llm_calls_repo

        return llm_calls_repo().first_span_for_agent_run(agent_run_id)
    except Exception:
        logger.debug("workflow telemetry: no agent span to link", exc_info=True)
        return None


def steps_finished(repo: Any, step_run_ids: Sequence[str]) -> None:
    try:
        if not step_run_ids or not _enabled():
            return
        rows = [r for r in repo.step_span_rows(list(step_run_ids)) if not _internal(r["step_path"])]
        for row in rows:
            try:
                emit_step(row, _agent_link(row["agent_run_id"]))
            except Exception:
                logger.warning("workflow telemetry: could not emit a step span", exc_info=True)
    except Exception:
        logger.warning("workflow telemetry: could not emit step spans", exc_info=True)


def runs_finished(repo: Any, run_ids: Sequence[str]) -> None:
    try:
        if not run_ids or not _enabled():
            return
        for row in repo.run_span_rows(list(run_ids)):
            try:
                emit_run(row)
            except Exception:
                logger.warning("workflow telemetry: could not emit a run span", exc_info=True)
    except Exception:
        logger.warning("workflow telemetry: could not emit run spans", exc_info=True)
