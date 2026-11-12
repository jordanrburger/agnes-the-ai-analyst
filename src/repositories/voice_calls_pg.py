from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

MIN_ALLOWANCE_SECONDS = 120
UNLEASED_GRACE_SECONDS = 120
WARNING_LEAD_SECONDS = 120
_ACTIVE = "state IN ('ringing', 'connected')"
_TERMINAL_STATES = frozenset({"ended", "failed"})


@dataclass(frozen=True)
class AdmissionLimits:
    instance_max: int
    agent_max: int
    max_call_seconds: int
    agent_monthly_seconds: int
    user_daily_seconds: int


@dataclass(frozen=True)
class Admission:
    admitted: bool
    reason: str | None
    allowance_seconds: int
    row: dict[str, Any] | None


def _row(row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    out = dict(row._mapping)
    for key, value in out.items():
        if isinstance(value, Decimal):
            out[key] = float(value)
    return out


def _month_start(now: datetime) -> datetime:
    utc = now.astimezone(UTC)
    return utc.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _day_start(now: datetime) -> datetime:
    utc = now.astimezone(UTC)
    return utc.replace(hour=0, minute=0, second=0, microsecond=0)


class VoiceCallsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def admit(
        self,
        *,
        call_id: str,
        agent_id: str,
        caller_user_id: str,
        channel: str,
        limits: AdmissionLimits,
        now: datetime,
        artifact: dict[str, Any] | None,
        config_snapshot: dict[str, Any],
        twilio_call_sid: str | None = None,
        caller_number: str | None = None,
    ) -> Admission:
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext('voice_admission'))"))
            counts = conn.execute(
                sa.text(
                    f"""SELECT
                          count(*) AS instance_active,
                          count(*) FILTER (WHERE agent_id = :agent) AS agent_active,
                          count(*) FILTER (WHERE caller_user_id = :user) AS caller_active,
                          COALESCE(sum(allowance_seconds) FILTER (WHERE agent_id = :agent), 0) AS agent_running,
                          COALESCE(sum(allowance_seconds) FILTER (WHERE caller_user_id = :user), 0) AS user_running
                        FROM voice_calls WHERE {_ACTIVE}"""
                ),
                {"agent": agent_id, "user": caller_user_id},
            ).one()
            reason = None
            if counts.instance_active >= limits.instance_max:
                reason = "instance_busy"
            elif counts.agent_active >= limits.agent_max:
                reason = "agent_busy"
            elif counts.caller_active > 0:
                reason = "caller_busy"
            if reason is not None:
                return Admission(False, reason, 0, None)
            consumed = conn.execute(
                sa.text(
                    """SELECT
                         COALESCE(sum(consumed_seconds) FILTER (
                           WHERE agent_id = :agent AND started_at >= :month), 0) AS agent_month,
                         COALESCE(sum(consumed_seconds) FILTER (
                           WHERE caller_user_id = :user AND started_at >= :day), 0) AS user_day
                       FROM voice_calls
                       WHERE consumed_seconds IS NOT NULL AND started_at >= LEAST(:month, :day)"""
                ),
                {"agent": agent_id, "user": caller_user_id, "month": _month_start(now), "day": _day_start(now)},
            ).one()
            allowance = min(
                limits.max_call_seconds,
                limits.agent_monthly_seconds - int(consumed.agent_month) - int(counts.agent_running),
                limits.user_daily_seconds - int(consumed.user_day) - int(counts.user_running),
            )
            if allowance < MIN_ALLOWANCE_SECONDS:
                return Admission(False, "allowance_too_small", max(allowance, 0), None)
            artifact = artifact or {}
            snapshot = {
                **config_snapshot,
                "allowance_seconds": allowance,
                "warning_at_s": allowance - WARNING_LEAD_SECONDS if allowance >= 2 * WARNING_LEAD_SECONDS else None,
            }
            row = conn.execute(
                sa.text(
                    """INSERT INTO voice_calls
                         (id, agent_id, caller_user_id, channel, twilio_call_sid, caller_number, state,
                          artifact_id, artifact_version, artifact_sha256, config_snapshot,
                          allowance_seconds, started_at)
                       VALUES (:id, :agent, :user, :channel, :sid, :number, 'ringing',
                          :art_id, :art_version, :art_sha, CAST(:snapshot AS JSONB), :allowance, :now)
                       RETURNING *"""
                ),
                {
                    "id": call_id,
                    "agent": agent_id,
                    "user": caller_user_id,
                    "channel": channel,
                    "sid": twilio_call_sid,
                    "number": caller_number,
                    "art_id": artifact.get("artifact_id"),
                    "art_version": artifact.get("artifact_version"),
                    "art_sha": artifact.get("artifact_sha256"),
                    "snapshot": json.dumps(snapshot),
                    "allowance": allowance,
                    "now": now,
                },
            ).first()
        return Admission(True, None, allowance, _row(row))

    def record_rejected(
        self,
        *,
        call_id: str,
        agent_id: str,
        caller_user_id: str | None,
        channel: str,
        reason: str,
        twilio_call_sid: str | None = None,
        caller_number: str | None = None,
    ) -> dict[str, Any]:
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    """INSERT INTO voice_calls
                         (id, agent_id, caller_user_id, channel, twilio_call_sid, caller_number, state,
                          end_reason, config_snapshot, consumed_seconds, started_at, ended_at)
                       VALUES (:id, :agent, :user, :channel, :sid, :number, 'rejected',
                          :reason, '{}'::jsonb, 0, :now, :now)
                       RETURNING *"""
                ),
                {
                    "id": call_id,
                    "agent": agent_id,
                    "user": caller_user_id,
                    "channel": channel,
                    "sid": twilio_call_sid,
                    "number": caller_number,
                    "reason": reason,
                    "now": now,
                },
            ).first()
        result = _row(row)
        assert result is not None
        return result

    def get(self, call_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.text("SELECT * FROM voice_calls WHERE id = :id"), {"id": call_id}).first()
        return _row(row)

    def get_by_chat_session_id(self, session_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT * FROM voice_calls WHERE chat_session_id = :sid "
                    "ORDER BY ended_at DESC NULLS LAST, started_at DESC LIMIT 1"
                ),
                {"sid": session_id},
            ).first()
        return _row(row)

    def get_by_call_sid(self, sid: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.text("SELECT * FROM voice_calls WHERE twilio_call_sid = :sid"), {"sid": sid}).first()
        return _row(row)

    def active_for_user(self, user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    f"SELECT * FROM voice_calls WHERE caller_user_id = :u AND {_ACTIVE} "
                    "ORDER BY started_at DESC LIMIT 1"
                ),
                {"u": user_id},
            ).first()
        return _row(row)

    def mark_connected(self, call_id: str, *, now: datetime) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE voice_calls SET state = 'connected', connected_at = :now "
                    "WHERE id = :id AND state = 'ringing'"
                ),
                {"id": call_id, "now": now},
            )
        return result.rowcount == 1

    def set_twilio_call_sid(self, call_id: str, sid: str) -> bool:
        with self._engine.begin() as conn:
            res = conn.execute(
                sa.text(
                    "UPDATE voice_calls SET twilio_call_sid = :sid "
                    "WHERE id = :id AND twilio_call_sid IS NULL AND state IN ('ringing', 'connected')"
                ),
                {"id": call_id, "sid": sid},
            )
        return res.rowcount == 1

    def acquire_lease(self, call_id: str, owner: str, ttl_s: int) -> int | None:
        expires = datetime.now(UTC) + timedelta(seconds=ttl_s)
        with self._engine.begin() as conn:
            token = conn.execute(
                sa.text(
                    f"""UPDATE voice_calls
                          SET lease_owner = :owner, lease_token = lease_token + 1, lease_expires_at = :exp
                        WHERE id = :id AND {_ACTIVE}
                        RETURNING lease_token"""
                ),
                {"id": call_id, "owner": owner, "exp": expires},
            ).scalar()
        return None if token is None else int(token)

    def renew_lease(
        self,
        call_id: str,
        token: int,
        ttl_s: int,
        *,
        provider_usage: dict[str, Any],
        estimated_cost_usd: float,
    ) -> bool:
        expires = datetime.now(UTC) + timedelta(seconds=ttl_s)
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    f"""UPDATE voice_calls
                          SET lease_expires_at = :exp,
                              provider_usage = CAST(:usage AS JSONB),
                              estimated_cost_usd = :cost
                        WHERE id = :id AND lease_token = :token AND {_ACTIVE}"""
                ),
                {
                    "id": call_id,
                    "token": token,
                    "exp": expires,
                    "usage": json.dumps(provider_usage),
                    "cost": estimated_cost_usd,
                },
            )
        return result.rowcount == 1

    def to_terminal(
        self, call_id: str, *, state: str, reason: str, now: datetime, chat_session_id: str
    ) -> dict[str, Any] | None:
        if state not in _TERMINAL_STATES:
            raise ValueError(f"not a terminal state: {state}")
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    f"""UPDATE voice_calls
                          SET state = :state,
                              end_reason = :reason,
                              ended_at = :now,
                              consumed_seconds = CASE
                                WHEN connected_at IS NULL THEN 0
                                ELSE GREATEST(0, CEIL(EXTRACT(EPOCH FROM (CAST(:now AS TIMESTAMPTZ) - connected_at))))
                              END,
                              chat_session_id = CASE
                                WHEN EXISTS (SELECT 1 FROM voice_call_transcript_chunks c WHERE c.call_id = voice_calls.id)
                                THEN :session_id
                                ELSE chat_session_id
                              END
                        WHERE id = :id AND {_ACTIVE}
                        RETURNING *"""
                ),
                {"id": call_id, "state": state, "reason": reason, "now": now, "session_id": chat_session_id},
            ).first()
        return _row(row)

    def append_chunk(self, call_id: str, seq: int, speaker: str, text: str, *, interrupted: bool = False) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """INSERT INTO voice_call_transcript_chunks (call_id, seq, speaker, text, interrupted)
                       VALUES (:id, :seq, :speaker, :text, :interrupted)
                       ON CONFLICT (call_id, seq) DO NOTHING"""
                ),
                {"id": call_id, "seq": seq, "speaker": speaker, "text": text, "interrupted": interrupted},
            )

    def mark_interrupted(self, call_id: str, seqs: list[int]) -> None:
        if not seqs:
            return
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE voice_call_transcript_chunks SET interrupted = true "
                    "WHERE call_id = :id AND seq = ANY(:seqs)"
                ),
                {"id": call_id, "seqs": list(seqs)},
            )

    def delete_chunks(self, call_id: str) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("DELETE FROM voice_call_transcript_chunks WHERE call_id = :id"),
                {"id": call_id},
            )
        return int(result.rowcount or 0)

    def chunks(self, call_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT call_id, seq, speaker, text, interrupted, created_at "
                    "FROM voice_call_transcript_chunks WHERE call_id = :id ORDER BY seq"
                ),
                {"id": call_id},
            ).fetchall()
        return [dict(r._mapping) for r in rows]

    def expired_leases(self, now: datetime) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"""SELECT * FROM voice_calls
                        WHERE {_ACTIVE}
                          AND (lease_expires_at < :now
                               OR (lease_expires_at IS NULL AND started_at < :unleased))
                        ORDER BY started_at"""
                ),
                {"now": now, "unleased": now - timedelta(seconds=UNLEASED_GRACE_SECONDS)},
            ).fetchall()
        return [r for r in (_row(x) for x in rows) if r is not None]

    def pending_post_end(self, older_than: datetime) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """SELECT * FROM voice_calls
                       WHERE state IN ('ended', 'failed') AND post_end_done_at IS NULL AND ended_at < :t
                       ORDER BY ended_at"""
                ),
                {"t": older_than},
            ).fetchall()
        return [r for r in (_row(x) for x in rows) if r is not None]

    def pending_hangups(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT * FROM voice_calls WHERE twilio_hangup_pending ORDER BY started_at")
            ).fetchall()
        return [r for r in (_row(x) for x in rows) if r is not None]

    def set_post_end_done(self, call_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE voice_calls SET post_end_done_at = COALESCE(post_end_done_at, :now) WHERE id = :id"),
                {"id": call_id, "now": datetime.now(UTC)},
            )

    def replace_chat_session_id(self, call_id: str, session_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE voice_calls SET chat_session_id = :s WHERE id = :id"),
                {"s": session_id, "id": call_id},
            )

    def set_chat_session_id(self, call_id: str, session_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE voice_calls SET chat_session_id = COALESCE(chat_session_id, :s) WHERE id = :id"),
                {"id": call_id, "s": session_id},
            )

    def set_hangup_pending(self, call_id: str, pending: bool) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE voice_calls SET twilio_hangup_pending = :p WHERE id = :id"),
                {"id": call_id, "p": pending},
            )

    def set_reconciled(self, call_id: str, *, cost_usd: float, twilio_minutes: int | None) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE voice_calls SET reconciled_cost_usd = :c, "
                    "twilio_minutes = COALESCE(CAST(:m AS INTEGER), twilio_minutes) WHERE id = :id"
                ),
                {"id": call_id, "c": cost_usd, "m": twilio_minutes},
            )

    def set_twilio_minutes(self, call_id: str, minutes: int) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE voice_calls SET twilio_minutes = :m WHERE id = :id"),
                {"id": call_id, "m": minutes},
            )

    def mark_reported(self, call_id: str, user_id: str) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    """UPDATE voice_calls SET reported_at = COALESCE(reported_at, :now)
                       WHERE id = :id AND caller_user_id = :u AND channel = 'phone'
                       RETURNING *"""
                ),
                {"id": call_id, "u": user_id, "now": datetime.now(UTC)},
            ).first()
        return _row(row)

    def usage_for_agent(self, agent_id: str, now: datetime) -> dict[str, Any]:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    f"""SELECT
                          count(*) FILTER (WHERE started_at >= :month AND state <> 'rejected') AS calls,
                          COALESCE(sum(consumed_seconds) FILTER (WHERE started_at >= :month), 0) AS seconds,
                          count(*) FILTER (WHERE {_ACTIVE}) AS active
                        FROM voice_calls WHERE agent_id = :agent"""
                ),
                {"agent": agent_id, "month": _month_start(now)},
            ).one()
        seconds = int(row.seconds)
        return {
            "calls_this_month": int(row.calls),
            "minutes_this_month": -(-seconds // 60),
            "active_calls": int(row.active),
        }

    def recent_phone_calls(self, user_id: str, limit: int = 20) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """SELECT * FROM voice_calls
                       WHERE caller_user_id = :u AND channel = 'phone'
                       ORDER BY started_at DESC LIMIT :n"""
                ),
                {"u": user_id, "n": limit},
            ).fetchall()
        return [r for r in (_row(x) for x in rows) if r is not None]
