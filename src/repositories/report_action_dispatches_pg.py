from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from src.artifacts.ids import prefixed

OPEN_STATES = ("pending", "authorized")


def _now() -> datetime:
    return datetime.now(UTC)


class ReportActionDispatchesPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def get(self, dispatch_id: str) -> dict[str, Any] | None:
        return self._one("SELECT * FROM report_action_dispatches WHERE id = :id", {"id": dispatch_id})

    def get_by_approval(self, session_id: str, approval_id: str) -> dict[str, Any] | None:
        return self._one(
            "SELECT * FROM report_action_dispatches WHERE session_id = :s AND approval_id = :a",
            {"s": session_id, "a": approval_id},
        )

    def consumed_for_run(self, run_id: str) -> dict[str, Any] | None:
        return self._one(
            "SELECT * FROM report_action_dispatches WHERE run_id = :r AND state = 'consumed'", {"r": run_id}
        )

    def open_for_run(self, run_id: str) -> dict[str, Any] | None:
        return self._one(
            "SELECT * FROM report_action_dispatches WHERE run_id = :r AND state = ANY(:st) AND expires_at > :now "
            "ORDER BY created_at DESC LIMIT 1",
            {"r": run_id, "st": list(OPEN_STATES), "now": _now()},
        )

    def latest_for_run(self, run_id: str) -> dict[str, Any] | None:
        return self._one(
            "SELECT * FROM report_action_dispatches WHERE run_id = :r ORDER BY created_at DESC LIMIT 1",
            {"r": run_id},
        )

    def register_pending(
        self,
        *,
        run_id: str,
        session_id: str,
        approval_id: str,
        runner_generation: int,
        source_id: str,
        tool_id: str,
        args_hash: str,
        arguments: dict[str, Any],
        preview: dict[str, Any],
        ttl_seconds: int,
    ) -> tuple[str, dict[str, Any] | None]:
        now = _now()
        params = {
            "id": prefixed("ard"),
            "r": run_id,
            "s": session_id,
            "a": approval_id,
            "g": runner_generation,
            "src": source_id,
            "t": tool_id,
            "h": args_hash,
            "args": json.dumps(arguments, separators=(",", ":"), ensure_ascii=False),
            "pv": json.dumps(preview, separators=(",", ":"), ensure_ascii=False),
            "exp": now + timedelta(seconds=ttl_seconds),
            "now": now,
        }
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtext(:slot))"),
                {"slot": f"report_action_dispatch:{run_id}"},
            )
            conn.execute(
                sa.text(
                    "UPDATE report_action_dispatches SET state = 'retired', retired_reason = 'expired', "
                    "updated_at = :now WHERE run_id = :r AND state = ANY(:st) AND expires_at <= :now"
                ),
                {"r": run_id, "st": list(OPEN_STATES), "now": now},
            )
            spent = conn.execute(
                sa.text("SELECT 1 FROM report_action_dispatches WHERE run_id = :r AND state = 'consumed'"),
                {"r": run_id},
            ).first()
            if spent is not None:
                return "spent", None
            busy = conn.execute(
                sa.text("SELECT 1 FROM report_action_dispatches WHERE run_id = :r AND state = ANY(:st)"),
                {"r": run_id, "st": list(OPEN_STATES)},
            ).first()
            if busy is not None:
                return "busy", None
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO report_action_dispatches (id, run_id, session_id, approval_id, runner_generation, "
                        "source_id, tool_id, args_hash, arguments, preview, state, expires_at, created_at, updated_at) "
                        "VALUES (:id, :r, :s, :a, :g, :src, :t, :h, CAST(:args AS JSONB), CAST(:pv AS JSONB), "
                        "'pending', :exp, :now, :now) "
                        "ON CONFLICT (session_id, approval_id) DO NOTHING RETURNING *"
                    ),
                    params,
                )
                .mappings()
                .first()
            )
        if row is None:
            return "duplicate", None
        return "registered", dict(row)

    def authorize(self, session_id: str, approval_id: str) -> dict[str, Any] | None:
        now = _now()
        return self._one(
            "UPDATE report_action_dispatches SET state = 'authorized', authorized_at = :now, updated_at = :now "
            "WHERE session_id = :s AND approval_id = :a AND state = 'pending' AND expires_at > :now RETURNING *",
            {"s": session_id, "a": approval_id, "now": now},
            write=True,
        )

    def retire(self, session_id: str, approval_id: str, reason: str) -> dict[str, Any] | None:
        return self._one(
            "UPDATE report_action_dispatches SET state = 'retired', retired_reason = :why, updated_at = :now "
            "WHERE session_id = :s AND approval_id = :a AND state = ANY(:st) RETURNING *",
            {"s": session_id, "a": approval_id, "why": reason, "st": list(OPEN_STATES), "now": _now()},
            write=True,
        )

    def note_undelivered_denial(self, session_id: str, approval_id: str) -> dict[str, Any] | None:
        return self._one(
            "UPDATE report_action_dispatches SET retired_reason = 'denial_undelivered', updated_at = :now "
            "WHERE session_id = :s AND approval_id = :a AND state = 'retired' AND retired_reason = 'denied' "
            "RETURNING *",
            {"s": session_id, "a": approval_id, "now": _now()},
            write=True,
        )

    def retire_open_for_session(self, session_id: str, reason: str) -> int:
        return self._count(
            "UPDATE report_action_dispatches SET state = 'retired', retired_reason = :why, updated_at = :now "
            "WHERE session_id = :s AND state = ANY(:st)",
            {"s": session_id, "why": reason, "st": list(OPEN_STATES), "now": _now()},
        )

    def retire_open_for_run(self, run_id: str, reason: str) -> int:
        return self._count(
            "UPDATE report_action_dispatches SET state = 'retired', retired_reason = :why, updated_at = :now "
            "WHERE run_id = :r AND state = ANY(:st)",
            {"r": run_id, "why": reason, "st": list(OPEN_STATES), "now": _now()},
        )

    def note_runner_decision(self, session_id: str, approval_id: str, decision: str) -> None:
        self._count(
            "UPDATE report_action_dispatches SET runner_decision = :d, updated_at = :now "
            "WHERE session_id = :s AND approval_id = :a",
            {"s": session_id, "a": approval_id, "d": decision, "now": _now()},
        )

    def consume(
        self, session_id: str, source_id: str, tool_id: str, args_hash: str
    ) -> tuple[str, dict[str, Any] | None]:
        now = _now()
        try:
            row = self._one(
                "UPDATE report_action_dispatches SET state = 'consumed', consumed_at = :now, updated_at = :now "
                "WHERE session_id = :s AND source_id = :src AND tool_id = :t AND args_hash = :h "
                "AND state = 'authorized' AND expires_at > :now RETURNING *",
                {"s": session_id, "src": source_id, "t": tool_id, "h": args_hash, "now": now},
                write=True,
            )
        except IntegrityError:
            return "second_write", None
        if row is None:
            return "refused", None
        return "consumed", row

    def record_result(self, dispatch_id: str, *, is_error: bool | None, summary: str) -> dict[str, Any] | None:
        return self._one(
            "UPDATE report_action_dispatches SET is_error = :e, result_summary = :sm, attempt_finished_at = :now, "
            "updated_at = :now WHERE id = :id AND state = 'consumed' AND attempt_finished_at IS NULL RETURNING *",
            {"id": dispatch_id, "e": is_error, "sm": summary[:200], "now": _now()},
            write=True,
        )

    def _one(self, sql: str, params: dict[str, Any], *, write: bool = False) -> dict[str, Any] | None:
        opener = self._engine.begin if write else self._engine.connect
        with opener() as conn:
            row = conn.execute(sa.text(sql), params).mappings().first()
        return dict(row) if row else None

    def _count(self, sql: str, params: dict[str, Any]) -> int:
        with self._engine.begin() as conn:
            return int(conn.execute(sa.text(sql), params).rowcount or 0)
