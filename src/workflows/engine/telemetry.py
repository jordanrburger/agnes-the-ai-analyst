from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.observability import otel

logger = logging.getLogger(__name__)

STEP_SPAN = "workflow.step"
RUN_SPAN = "workflow.run"
ERROR_STATES = ("failed", "rejected")

_RUN_SQL = (
    "SELECT r.id, r.root_run_id, r.parent_run_id, r.depth, r.artifact_id, r.trigger_kind, r.mode, r.state, "
    "r.started_at, r.finished_at, a.version_number FROM workflow_runs r "
    "LEFT JOIN workflow_activations a ON a.id = r.activation_id "
    "WHERE r.id = ANY(CAST(:ids AS VARCHAR[])) AND r.finished_at IS NOT NULL"
)
_STEP_SQL = (
    "SELECT s.id, s.run_id, s.step_path, s.attempts, s.state, s.started_at, s.finished_at, s.agent_run_id, "
    "r.root_run_id, r.parent_run_id, r.depth, r.artifact_id, r.trigger_kind, r.mode, a.version_number "
    "FROM workflow_step_runs s JOIN workflow_runs r ON r.id = s.run_id "
    "LEFT JOIN workflow_activations a ON a.id = r.activation_id "
    "WHERE s.id = ANY(CAST(:ids AS VARCHAR[])) AND s.finished_at IS NOT NULL"
)
_LINK_SQL = (
    "SELECT c.trace_id, c.span_id FROM agent_runs a JOIN llm_calls c ON c.session_id = a.session_id "
    "WHERE a.id = :id AND c.trace_id IS NOT NULL AND c.span_id IS NOT NULL ORDER BY c.created_at LIMIT 1"
)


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


def _agent_link(conn: Any, agent_run_id: str | None) -> tuple[str, str] | None:
    if not agent_run_id:
        return None
    try:
        found = conn.execute(sa.text(_LINK_SQL), {"id": agent_run_id}).first()
    except Exception:
        logger.debug("workflow telemetry: no agent span to link", exc_info=True)
        return None
    return (str(found[0]), str(found[1])) if found is not None else None


def steps_finished(engine: Engine, step_run_ids: Sequence[str]) -> None:
    if not step_run_ids or not _enabled():
        return
    try:
        with engine.connect() as conn:
            rows = [dict(r) for r in conn.execute(sa.text(_STEP_SQL), {"ids": list(step_run_ids)}).mappings()]
            links = {r["id"]: _agent_link(conn, r["agent_run_id"]) for r in rows}
        for row in rows:
            try:
                emit_step(row, links[row["id"]])
            except Exception:
                logger.warning("workflow telemetry: could not emit a step span", exc_info=True)
    except Exception:
        logger.warning("workflow telemetry: could not emit step spans", exc_info=True)


def runs_finished(engine: Engine, run_ids: Sequence[str]) -> None:
    if not run_ids or not _enabled():
        return
    try:
        with engine.connect() as conn:
            rows = [dict(r) for r in conn.execute(sa.text(_RUN_SQL), {"ids": list(run_ids)}).mappings()]
        for row in rows:
            try:
                emit_run(row)
            except Exception:
                logger.warning("workflow telemetry: could not emit a run span", exc_info=True)
    except Exception:
        logger.warning("workflow telemetry: could not emit run spans", exc_info=True)
