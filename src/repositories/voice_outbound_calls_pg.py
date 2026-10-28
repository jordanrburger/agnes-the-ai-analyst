from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

TERMINAL_STATES = ("done", "failed", "cancelled")
OPEN_STATES = (
    "intent",
    "submitting",
    "placement_unknown",
    "queued",
    "ringing",
    "in_progress",
    "stop_pending",
    "ended",
    "result_pending",
)
_RANK_SQL = (
    "CASE {col} WHEN 'intent' THEN 0 WHEN 'submitting' THEN 1 WHEN 'placement_unknown' THEN 2 WHEN 'queued' THEN 3 "
    "WHEN 'ringing' THEN 4 WHEN 'in_progress' THEN 5 WHEN 'stop_pending' THEN 6 WHEN 'ended' THEN 7 "
    "WHEN 'result_pending' THEN 8 ELSE 9 END"
)
_RANKS = {
    "intent": 0,
    "submitting": 1,
    "placement_unknown": 2,
    "queued": 3,
    "ringing": 4,
    "in_progress": 5,
    "stop_pending": 6,
    "ended": 7,
    "result_pending": 8,
}
PROVIDER_TERMINAL = (
    "completed",
    "busy",
    "failed",
    "no-answer",
    "canceled",
    "refused",
    "not_placed",
)
_ADMISSION_LOCK = "SELECT pg_advisory_xact_lock(hashtext('voice_outbound_admission'))"


@dataclass(frozen=True)
class Reservation:
    row: dict[str, Any] | None
    created: bool
    reason: str | None = None


def _row(row: Any) -> dict[str, Any] | None:
    return dict(row._mapping) if row is not None else None


def rank_of(state: str) -> int:
    return _RANKS.get(state, 9)


class VoiceOutboundCallsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def reserve(
        self,
        *,
        call_id: str,
        correlation_id: str,
        root_run_id: str,
        run_id: str,
        step_run_id: str,
        invocation_id: str,
        invocation_key: str,
        owner_user_id: str,
        agent_id: str,
        to_e164: str,
        caller_id: str,
        brief: str,
        questions: list[str],
        language: str,
        payload_digest: str,
        plan: dict[str, Any],
        conversation_limit_s: int,
        max_per_day: int,
        now: datetime,
    ) -> Reservation:
        with self._engine.begin() as conn:
            conn.execute(sa.text(_ADMISSION_LOCK))
            existing = conn.execute(
                sa.text("SELECT * FROM voice_outbound_calls WHERE root_run_id = :root AND invocation_key = :key"),
                {"root": root_run_id, "key": invocation_key},
            ).first()
            if existing is not None:
                return Reservation(_row(existing), False)
            counted = conn.execute(
                sa.text("SELECT count(*) FROM voice_outbound_calls WHERE counts_toward_cap AND created_at >= :since"),
                {"since": now - timedelta(hours=24)},
            ).scalar_one()
            if int(counted) >= max_per_day:
                return Reservation(None, False, "daily_cap")
            row = conn.execute(
                sa.text(
                    "INSERT INTO voice_outbound_calls (id, correlation_id, root_run_id, run_id, step_run_id, "
                    "invocation_id, invocation_key, owner_user_id, agent_id, to_e164, caller_id, brief, questions, "
                    "language, payload_digest, plan, conversation_limit_s, created_at, updated_at) VALUES "
                    "(:id, :corr, :root, :run, :step, :inv, :key, :owner, :agent, :to, :caller, :brief, "
                    "CAST(:questions AS JSONB), :language, :digest, CAST(:plan AS JSONB), :limit, :now, :now) "
                    "RETURNING *"
                ),
                {
                    "id": call_id,
                    "corr": correlation_id,
                    "root": root_run_id,
                    "run": run_id,
                    "step": step_run_id,
                    "inv": invocation_id,
                    "key": invocation_key,
                    "owner": owner_user_id,
                    "agent": agent_id,
                    "to": to_e164,
                    "caller": caller_id,
                    "brief": brief,
                    "questions": json.dumps(questions),
                    "language": language,
                    "digest": payload_digest,
                    "plan": json.dumps(plan),
                    "limit": conversation_limit_s,
                    "now": now,
                },
            ).first()
        return Reservation(_row(row), True)

    def get(self, call_id: str) -> dict[str, Any] | None:
        return self._one("WHERE id = :v", call_id)

    def get_by_correlation(self, correlation_id: str) -> dict[str, Any] | None:
        return self._one("WHERE correlation_id = :v", correlation_id)

    def get_by_sid(self, sid: str) -> dict[str, Any] | None:
        return self._one("WHERE twilio_call_sid = :v", sid)

    def get_by_voice_call_id(self, voice_call_id: str) -> dict[str, Any] | None:
        return self._one("WHERE voice_call_id = :v", voice_call_id)

    def get_by_key(self, root_run_id: str, invocation_key: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT * FROM voice_outbound_calls WHERE root_run_id = :root AND invocation_key = :key"),
                {"root": root_run_id, "key": invocation_key},
            ).first()
        return _row(row)

    def _one(self, where: str, value: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.text(f"SELECT * FROM voice_outbound_calls {where}"), {"v": value}).first()
        return _row(row)

    def _update(self, call_id: str, assignments: str, params: dict[str, Any], guard: str = "") -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    f"UPDATE voice_outbound_calls SET {assignments}, updated_at = CURRENT_TIMESTAMP "
                    f"WHERE id = :id {guard} RETURNING *"
                ),
                {"id": call_id, **params},
            ).first()
        return _row(row)

    def attach_budget(self, call_id: str, reservation_id: str, reserved_usd: Decimal) -> dict[str, Any] | None:
        return self._update(
            call_id,
            "reservation_id = :rid, reserved_usd = :usd",
            {"rid": reservation_id, "usd": reserved_usd},
            "AND reservation_id IS NULL",
        )

    def attach_voice_call(
        self, call_id: str, voice_call_id: str, placement_deadline_at: datetime, conversation_deadline_at: datetime
    ) -> dict[str, Any] | None:
        return self._update(
            call_id,
            "voice_call_id = :v, placement_deadline_at = :p, conversation_deadline_at = :c",
            {"v": voice_call_id, "p": placement_deadline_at, "c": conversation_deadline_at},
            "AND voice_call_id IS NULL",
        )

    def claim_submit(self, call_id: str, now: datetime) -> dict[str, Any] | None:
        return self._update(
            call_id,
            "state = 'submitting', submitted_at = :now",
            {"now": now},
            "AND state = 'intent' AND cancel_requested_at IS NULL",
        )

    def submit_accepted(self, call_id: str, sid: str) -> dict[str, Any] | None:
        return self._update(
            call_id,
            "twilio_call_sid = COALESCE(twilio_call_sid, :sid), "
            "state = CASE WHEN state IN ('submitting', 'placement_unknown') THEN 'queued' ELSE state END",
            {"sid": sid},
            "AND (twilio_call_sid IS NULL OR twilio_call_sid = :sid)",
        )

    def submit_unknown(self, call_id: str) -> dict[str, Any] | None:
        return self._update(call_id, "state = 'placement_unknown'", {}, "AND state = 'submitting'")

    def submit_refused(self, call_id: str, reason: str, result: dict[str, Any], now: datetime) -> dict[str, Any] | None:
        return self._update(
            call_id,
            "state = 'failed', counts_toward_cap = false, provider_status = :reason, "
            "result = CAST(:result AS JSONB), result_at = :now, ended_at = :now",
            {"reason": reason, "result": json.dumps(result), "now": now},
            "AND state IN ('intent', 'submitting')",
        )

    def expire_intent(self, call_id: str, result: dict[str, Any], now: datetime) -> dict[str, Any] | None:
        return self._update(
            call_id,
            "state = 'failed', counts_toward_cap = false, provider_status = 'not_placed', "
            "result = CAST(:result AS JSONB), result_at = :now, ended_at = :now",
            {"result": json.dumps(result), "now": now},
            "AND state = 'intent' AND submitted_at IS NULL",
        )

    def begin_model_attempt(self, call_id: str, now: datetime) -> bool:
        return (
            self._update(
                call_id,
                "model_attempts_started = model_attempts_started + 1, model_last_started_at = :now",
                {"now": now},
                "AND result IS NULL AND cost_settled_at IS NULL AND state NOT IN ('done', 'failed', 'cancelled')",
            )
            is not None
        )

    def end_model_attempt(self, call_id: str) -> None:
        self._update(call_id, "model_attempts_finished = model_attempts_finished + 1", {})

    def refresh_result_provider(self, call_id: str) -> None:
        self._update(
            call_id,
            "result = result || jsonb_build_object('provider_status', provider_status, 'duration_s', call_seconds)",
            {},
            "AND result IS NOT NULL AND state = 'done'",
        )

    def terminal_with_unknown_invocation(self, after: str, limit: int) -> list[dict[str, Any]]:
        return self._list(
            "WHERE invocation_id IN (SELECT id FROM workflow_invocations WHERE state = 'outcome_unknown') "
            "AND state IN ('done', 'failed', 'cancelled') AND id > :after ORDER BY id LIMIT :limit",
            {"after": after, "limit": limit},
        )

    def discard_intent(self, call_id: str) -> bool:
        with self._engine.begin() as conn:
            res = conn.execute(
                sa.text("DELETE FROM voice_outbound_calls WHERE id = :id AND state = 'intent'"), {"id": call_id}
            )
        return res.rowcount == 1

    def bind_sid(self, call_id: str, sid: str) -> dict[str, Any] | None:
        return self.submit_accepted(call_id, sid)

    def advance(
        self,
        call_id: str,
        state: str,
        *,
        provider_status: str | None = None,
        now: datetime,
        call_seconds: int | None = None,
        stop_reason: str | None = None,
    ) -> dict[str, Any] | None:
        rank = _RANK_SQL.format(col="state")
        target = rank_of(state)
        sets = ["state = :state", "provider_status = COALESCE(CAST(:ps AS VARCHAR), provider_status)"]
        sets.append("stop_reason = COALESCE(CAST(:sr AS VARCHAR), stop_reason)")
        params: dict[str, Any] = {"state": state, "ps": provider_status, "sr": stop_reason}
        if state == "in_progress":
            sets.append("answered_at = COALESCE(answered_at, :now)")
            params["now"] = now
        if state == "ended":
            sets.append("ended_at = COALESCE(ended_at, :now)")
            sets.append("call_seconds = COALESCE(CAST(:secs AS INTEGER), call_seconds)")
            sets.append(
                "post_processing_deadline_at = COALESCE(post_processing_deadline_at, CAST(:now AS TIMESTAMPTZ) + "
                "INTERVAL '2 minutes')"
            )
            params["now"] = now
            params["secs"] = call_seconds
        return self._update(call_id, ", ".join(sets), params, f"AND {rank} < {target} AND state <> 'cancelled'")

    def merge_provider(self, call_id: str, provider_status: str | None, call_seconds: int | None) -> None:
        self._update(
            call_id,
            "provider_status = CASE WHEN CAST(:ps AS VARCHAR) IS NULL THEN provider_status "
            "WHEN provider_status IS NULL OR NOT provider_status = ANY(CAST(:terminal AS VARCHAR[])) THEN :ps "
            "ELSE provider_status END, call_seconds = CASE WHEN CAST(:ps AS VARCHAR) IS NOT NULL "
            "THEN COALESCE(CAST(:secs AS INTEGER), call_seconds) "
            "ELSE COALESCE(call_seconds, CAST(:secs AS INTEGER)) END",
            {"ps": provider_status, "secs": call_seconds, "terminal": list(PROVIDER_TERMINAL)},
            "AND state <> 'cancelled'",
        )

    def note_status(self, call_id: str, provider_status: str) -> None:
        self._update(call_id, "provider_status = :ps", {"ps": provider_status}, "AND state NOT IN ('done', 'failed')")

    def mark_result_enqueued(self, call_id: str, now: datetime) -> dict[str, Any] | None:
        return self._update(
            call_id,
            "state = CASE WHEN state = 'ended' THEN 'result_pending' ELSE state END, "
            "result_job_enqueued_at = COALESCE(result_job_enqueued_at, :now)",
            {"now": now},
            "AND state IN ('ended', 'result_pending')",
        )

    def set_transcript_session(self, call_id: str, session_id: str) -> None:
        self._update(call_id, "transcript_session_id = :s", {"s": session_id})

    def publish_result(
        self,
        call_id: str,
        result: dict[str, Any],
        *,
        state: str,
        now: datetime,
        resolve: Callable[
            [dict[str, Any], Connection], tuple[Decimal | None, Decimal | None, str | None, Decimal | None, bool]
        ],
    ) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            locked = conn.execute(
                sa.text("SELECT * FROM voice_outbound_calls WHERE id = :id FOR UPDATE"), {"id": call_id}
            ).first()
            if locked is None:
                return None
            current = dict(locked._mapping)
            if current["result"] is not None or current["state"] in TERMINAL_STATES:
                return None
            gemini, twilio, currency, summary, final = resolve(current, conn)
            row = conn.execute(
                sa.text(
                    "UPDATE voice_outbound_calls SET result = CAST(:result AS JSONB) || jsonb_build_object("
                    "'provider_status', COALESCE(provider_status, CAST(:result AS JSONB) ->> 'provider_status'), "
                    "'duration_s', COALESCE(call_seconds, CAST(CAST(:result AS JSONB) ->> 'duration_s' AS INTEGER))), "
                    "result_at = :now, state = :state, gemini_cost_usd = :g, twilio_cost = :t, "
                    "twilio_currency = :cur, summary_cost_usd = :s, cost_final = :final, "
                    "updated_at = CURRENT_TIMESTAMP WHERE id = :id RETURNING *"
                ),
                {
                    "id": call_id,
                    "result": json.dumps(result),
                    "now": now,
                    "state": state,
                    "g": gemini,
                    "t": twilio,
                    "cur": currency,
                    "s": summary,
                    "final": final,
                },
            ).first()
        return _row(row)

    def update_costs(
        self,
        call_id: str,
        *,
        gemini_cost_usd: Decimal | None,
        twilio_cost: Decimal | None,
        twilio_currency: str | None,
        summary_cost_usd: Decimal | None,
        cost_final: bool,
    ) -> dict[str, Any] | None:
        return self._update(
            call_id,
            "gemini_cost_usd = :g, twilio_cost = :t, twilio_currency = :cur, summary_cost_usd = :s, "
            "cost_final = :final",
            {
                "g": gemini_cost_usd,
                "t": twilio_cost,
                "cur": twilio_currency,
                "s": summary_cost_usd,
                "final": cost_final,
            },
            "AND cost_settled_at IS NULL",
        )

    def mark_cost_settled(self, call_id: str, now: datetime) -> None:
        self._update(call_id, "cost_settled_at = :now", {"now": now}, "AND cost_settled_at IS NULL")

    def request_cancel(self, call_id: str, now: datetime) -> dict[str, Any] | None:
        return self._update(
            call_id, "cancel_requested_at = COALESCE(cancel_requested_at, :now)", {"now": now}, "AND state <> 'done'"
        )

    def confirm_hangup(self, call_id: str, now: datetime) -> dict[str, Any] | None:
        return self._update(
            call_id,
            "hangup_confirmed_at = COALESCE(hangup_confirmed_at, :now), "
            "state = CASE WHEN state IN ('done', 'failed') THEN state ELSE 'cancelled' END, "
            "ended_at = COALESCE(ended_at, :now)",
            {"now": now},
            "AND cancel_requested_at IS NOT NULL",
        )

    def confirm_cancelled_unplaced(self, call_id: str, now: datetime) -> dict[str, Any] | None:
        return self._update(
            call_id,
            "state = 'cancelled', counts_toward_cap = false, ended_at = COALESCE(ended_at, :now)",
            {"now": now},
            "AND state = 'intent' AND cancel_requested_at IS NOT NULL",
        )

    def open_calls(self, limit: int) -> list[dict[str, Any]]:
        return self._list(
            "WHERE state = ANY(CAST(:states AS VARCHAR[])) ORDER BY updated_at LIMIT :limit",
            {"states": list(OPEN_STATES), "limit": limit},
        )

    def cancel_pending(self, limit: int) -> list[dict[str, Any]]:
        return self._list(
            "WHERE cancel_requested_at IS NOT NULL AND hangup_confirmed_at IS NULL "
            "AND twilio_call_sid IS NOT NULL ORDER BY updated_at LIMIT :limit",
            {"limit": limit},
        )

    def cost_unsettled(self, limit: int) -> list[dict[str, Any]]:
        return self._list(
            "WHERE reservation_id IS NOT NULL AND cost_settled_at IS NULL "
            "AND state IN ('done', 'failed', 'cancelled') ORDER BY updated_at LIMIT :limit",
            {"limit": limit},
        )

    def _list(self, tail: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(f"SELECT * FROM voice_outbound_calls {tail}"), params).fetchall()
        return [r for r in (_row(x) for x in rows) if r is not None]

    def count_since(self, since: datetime) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text("SELECT count(*) FROM voice_outbound_calls WHERE counts_toward_cap AND created_at >= :s"),
                    {"s": since},
                ).scalar_one()
            )
