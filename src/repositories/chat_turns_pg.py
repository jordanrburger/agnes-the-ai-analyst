from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.repositories.agent_runs_pg import (
    CANCEL_RETRY_BASE_S,
    CANCEL_RETRY_MAX_S,
    CHAT_TRIGGER_KIND,
    confirm_cancel_on,
    set_cancel_flag_on,
)
from src.repositories.chat_messages_pg import insert_message_on

EVIDENCE_UNKNOWN = "unknown"
EVIDENCE_UNVERIFIED = "unverified"
EVIDENCE_VERIFIED = "verified"

EXEC_RESERVED = "reserved"
EXEC_DELIVERED = "delivered"
EXEC_AMBIGUOUS = "ambiguous"
EXEC_ENDED = "ended"
EXEC_QUIESCED = "quiesced"

OPEN_EXEC_STATES = (EXEC_RESERVED, EXEC_DELIVERED, EXEC_AMBIGUOUS)

RESERVATION_OK = "ok"
RESERVATION_UNTRACKED = "untracked"
RESERVATION_OPEN_TURN = "open_turn"
RESERVATION_FENCED = "fenced"
RESERVATION_QUIESCING = "quiescing"

STOP_REQUESTED = "requested"
STOP_STOPPED = "stopped"
STOP_FINISHED = "finished"
STOP_NOT_FOUND = "not_found"

STOP_STATE_REQUESTED = "requested"
STOP_STATE_CONFIRMED = "confirmed"
STOP_STATE_UNCONFIRMED = "unconfirmed"
STOP_UNCONFIRMED = "unconfirmed"
MAX_STOP_ATTEMPTS = 6
STOP_EXPIRY_SECONDS = 3600

OUTCOME_STOPPED = "stopped"
REASON_STOPPED_BY_USER = "stopped_by_user"
REASON_STOPPED_WITH_PREVIOUS = "stopped_with_previous"

_DISPATCH_STATEMENT_TIMEOUT_MS = 2000

_LEASE = "(CAST(:lease AS double precision) * interval '1 second')"

_OWNED = (
    "EXISTS (SELECT 1 FROM chat_owner o WHERE o.chat_id = :chat_id "
    "AND o.generation = :generation AND o.owner_gateway = :owner)"
)


def _bound(conn: sa.engine.Connection, milliseconds: int = 2000) -> None:
    conn.execute(sa.text(f"SET LOCAL statement_timeout = {int(milliseconds)}"))
    conn.execute(sa.text(f"SET LOCAL lock_timeout = {int(milliseconds)}"))
    conn.execute(sa.text(f"SET LOCAL idle_in_transaction_session_timeout = {int(milliseconds) * 5}"))


def _hold(conn: sa.engine.Connection, chat_id: str, owner: str, generation: int) -> bool:
    row = conn.execute(
        sa.text(
            "SELECT 1 FROM chat_owner WHERE chat_id = :chat_id AND owner_gateway = :owner "
            "AND generation = :generation FOR SHARE"
        ),
        {"chat_id": chat_id, "owner": owner, "generation": generation},
    ).first()
    return row is not None


def _rank(column: str) -> str:
    return f"(CASE {column} WHEN 'verified' THEN 2 WHEN 'unverified' THEN 1 ELSE 0 END)"


EVIDENCE_SOURCES = frozenset(
    {
        "executor_end",
        "not_submitted",
        "unverified",
        "done_unverified",
        "verified_termination",
        "unverified_recovery",
    }
)
UNKNOWN_EVIDENCE_SOURCE = "unknown"


def _evidence_params(level: str, source: str) -> dict[str, str]:
    return {
        "ev_level": level,
        "ev_source": source if source in EVIDENCE_SOURCES else UNKNOWN_EVIDENCE_SOURCE,
    }


def _raise_evidence(level: str) -> str:
    target = 2 if level == EVIDENCE_VERIFIED else 1
    clause = (
        f"evidence = CASE WHEN {_rank('evidence')} < {target} THEN CAST(:ev_level AS text) ELSE evidence END, "
        f"evidence_source = CASE WHEN {_rank('evidence')} < {target} THEN CAST(:ev_source AS text) "
        "ELSE evidence_source END, "
        f"evidence_at = CASE WHEN {_rank('evidence')} < {target} THEN now() ELSE evidence_at END"
    )
    if level != EVIDENCE_VERIFIED:
        return clause
    pending = "stop_requested_at IS NOT NULL AND stop_confirmed_at IS NULL"
    return (
        f"{clause}, "
        f"stop_confirmed_at = CASE WHEN {pending} THEN now() ELSE stop_confirmed_at END, "
        f"stop_confirm_source = CASE WHEN {pending} THEN CAST(:ev_source AS text) ELSE stop_confirm_source END"
    )


def _confirm_run_flag(conn: sa.engine.Connection, chat_id: str, turn_id: str) -> None:
    conn.execute(
        sa.text(
            "UPDATE agent_runs SET cancel_confirmed_at = now() WHERE session_id = :chat_id AND turn_id = :turn_id "
            "AND trigger_kind = :chat AND cancel_requested_at IS NOT NULL AND cancel_confirmed_at IS NULL"
        ),
        {"chat_id": chat_id, "turn_id": turn_id, "chat": CHAT_TRIGGER_KIND},
    )


@dataclass(frozen=True)
class Reservation:
    status: str
    seq: int | None = None


FINALIZE_APPLIED = "applied"
FINALIZE_ALREADY = "already"
FINALIZE_FENCED = "fenced"
FINALIZE_UNTRACKED = "untracked"
FINALIZE_FAILED = "failed"


@dataclass(frozen=True)
class Finalized:
    status: str
    assistant_message_id: str | None = None


@dataclass(frozen=True)
class RecoveredTurn:
    turn_id: str
    outcome_created: bool
    assistant_message_id: str | None
    outcome: str | None = None
    stop_confirmed: bool = False


@dataclass(frozen=True)
class StopRequest:
    state: str
    created: bool = False
    run_id: str | None = None


@dataclass(frozen=True)
class StopQuiesce:
    begun: bool
    reason: str = ""


def _gen_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(6)}"


def _interrupted_tool_calls(reason: str) -> list[dict]:
    return [{"interrupted": True, "reason": reason}]


class ChatTurnsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def acquire_owner(self, chat_id: str, gateway: str, lease_seconds: float) -> int | None:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "INSERT INTO chat_owner (chat_id, owner_gateway, generation, lease_expires_at) "
                    f"VALUES (:chat_id, :gateway, 1, now() + {_LEASE}) "
                    "ON CONFLICT (chat_id) DO UPDATE SET "
                    "owner_gateway = :gateway, generation = chat_owner.generation + 1, "
                    f"lease_expires_at = now() + {_LEASE}, updated_at = now() "
                    "WHERE chat_owner.owner_gateway = :gateway OR chat_owner.lease_expires_at < now() "
                    "RETURNING generation"
                ),
                {"chat_id": chat_id, "gateway": gateway, "lease": lease_seconds},
            ).first()
        return int(row[0]) if row is not None else None

    def renew_owner(self, chat_id: str, gateway: str, generation: int, lease_seconds: float) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    f"UPDATE chat_owner SET lease_expires_at = now() + {_LEASE}, updated_at = now() "
                    "WHERE chat_id = :chat_id AND owner_gateway = :gateway AND generation = :generation"
                ),
                {"chat_id": chat_id, "gateway": gateway, "generation": generation, "lease": lease_seconds},
            )
        return result.rowcount == 1

    def release_owner(self, chat_id: str, gateway: str, generation: int) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE chat_owner SET lease_expires_at = now(), updated_at = now() "
                    "WHERE chat_id = :chat_id AND owner_gateway = :gateway AND generation = :generation"
                ),
                {"chat_id": chat_id, "gateway": gateway, "generation": generation},
            )
        return result.rowcount == 1

    def get_owner(self, chat_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT chat_id, owner_gateway, generation, lease_expires_at, "
                        "lease_expires_at > now() AS lease_live, quiesce_generation, "
                        "quiesce_sandbox_id, quiesce_started_at FROM chat_owner WHERE chat_id = :chat_id"
                    ),
                    {"chat_id": chat_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row is not None else None

    def begin_quiesce(self, chat_id: str, gateway: str, generation: int, sandbox_id: str | None) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE chat_owner SET quiesce_generation = :generation, quiesce_sandbox_id = :sandbox_id, "
                    "quiesce_started_at = now(), updated_at = now() "
                    "WHERE chat_id = :chat_id AND owner_gateway = :gateway AND generation = :generation "
                    "AND lease_expires_at > now()"
                ),
                {"chat_id": chat_id, "gateway": gateway, "generation": generation, "sandbox_id": sandbox_id},
            )
        return result.rowcount == 1

    def begin_stop_quiesce(
        self, chat_id: str, gateway: str, generation: int, turn_id: str, sandbox_id: str
    ) -> StopQuiesce:
        with self._engine.begin() as conn:
            _bound(conn, _DISPATCH_STATEMENT_TIMEOUT_MS)
            owner = (
                conn.execute(
                    sa.text(
                        "SELECT owner_gateway, generation, quiesce_generation, quiesce_sandbox_id, "
                        "lease_expires_at > now() AS lease_live "
                        "FROM chat_owner WHERE chat_id = :chat_id FOR UPDATE"
                    ),
                    {"chat_id": chat_id},
                )
                .mappings()
                .first()
            )
            if (
                owner is None
                or owner["owner_gateway"] != gateway
                or int(owner["generation"]) != generation
                or not owner["lease_live"]
            ):
                return StopQuiesce(False, "not_owner")
            resuming = (
                owner["quiesce_generation"] is not None
                and int(owner["quiesce_generation"]) <= generation
                and owner["quiesce_sandbox_id"] == sandbox_id
            )
            if owner["quiesce_generation"] is not None and not resuming:
                return StopQuiesce(False, "quiescing")
            turn = (
                conn.execute(
                    sa.text(
                        "SELECT seq, generation, sandbox_id, exec_state, stop_requested_at, stop_confirmed_at "
                        "FROM chat_turns WHERE chat_id = :chat_id AND turn_id = :turn_id FOR UPDATE"
                    ),
                    {"chat_id": chat_id, "turn_id": turn_id},
                )
                .mappings()
                .first()
            )
            if turn is None or turn["stop_requested_at"] is None:
                return StopQuiesce(False, "no_stop_request")
            if turn["stop_confirmed_at"] is not None:
                return StopQuiesce(False, "stop_resolved")
            if turn["exec_state"] not in (EXEC_DELIVERED, EXEC_AMBIGUOUS):
                return StopQuiesce(False, "not_executing")
            if turn["sandbox_id"] != sandbox_id or int(turn["generation"]) > generation:
                return StopQuiesce(False, "sandbox_mismatch")
            executing_seq = conn.execute(
                sa.text(
                    "SELECT MIN(seq) FROM chat_turns WHERE chat_id = :chat_id "
                    "AND exec_state IN ('delivered', 'ambiguous')"
                ),
                {"chat_id": chat_id},
            ).scalar_one()
            if executing_seq is None or int(executing_seq) != int(turn["seq"]):
                return StopQuiesce(False, "not_executing")
            session_sandbox = conn.execute(
                sa.text("SELECT sandbox_id FROM chat_sessions WHERE id = :chat_id FOR SHARE"),
                {"chat_id": chat_id},
            ).scalar_one_or_none()
            if session_sandbox != sandbox_id:
                return StopQuiesce(False, "sandbox_replaced")
            conn.execute(
                sa.text(
                    "UPDATE chat_owner SET quiesce_generation = :generation, quiesce_sandbox_id = :sandbox_id, "
                    "quiesce_started_at = now(), updated_at = now() WHERE chat_id = :chat_id"
                ),
                {"chat_id": chat_id, "generation": generation, "sandbox_id": sandbox_id},
            )
        return StopQuiesce(True)

    def request_stop(self, chat_id: str, turn_id: str, user_id: str) -> StopRequest:
        with self._engine.begin() as conn:
            _bound(conn)
            turn = (
                conn.execute(
                    sa.text(
                        "SELECT outcome, evidence, evidence_source, exec_state, stop_requested_at, stop_confirmed_at, "
                        "stop_signal_attempts, "
                        "stop_requested_at < now() - make_interval(secs => :expiry) AS expired "
                        "FROM chat_turns WHERE chat_id = :chat_id AND turn_id = :turn_id FOR UPDATE"
                    ),
                    {"chat_id": chat_id, "turn_id": turn_id, "expiry": STOP_EXPIRY_SECONDS},
                )
                .mappings()
                .first()
            )
            if turn is None:
                return StopRequest(STOP_NOT_FOUND)
            if turn["stop_requested_at"] is not None:
                if turn["stop_confirmed_at"] is not None:
                    return StopRequest(STOP_STOPPED)
                exhausted = int(turn["stop_signal_attempts"]) >= MAX_STOP_ATTEMPTS or bool(turn["expired"])
                if not exhausted:
                    return StopRequest(STOP_REQUESTED)
                if turn["exec_state"] not in OPEN_EXEC_STATES:
                    return StopRequest(STOP_UNCONFIRMED)
                conn.execute(
                    sa.text(
                        "UPDATE chat_turns SET stop_requested_at = now(), stop_requested_by = :user_id, "
                        "stop_signal_attempts = 0, stop_signalled_at = NULL "
                        "WHERE chat_id = :chat_id AND turn_id = :turn_id"
                    ),
                    {"user_id": user_id, "chat_id": chat_id, "turn_id": turn_id},
                )
                return StopRequest(STOP_REQUESTED, True)
            proven = turn["evidence"] == EVIDENCE_VERIFIED
            if proven and turn["outcome"] is not None:
                return StopRequest(STOP_FINISHED)
            now = datetime.now(UTC)
            conn.execute(
                sa.text(
                    "UPDATE chat_turns SET stop_requested_at = :now, stop_requested_by = :user_id, "
                    "stop_confirmed_at = CASE WHEN CAST(:proven AS boolean) THEN CAST(:now AS timestamptz) ELSE NULL END, "
                    "stop_confirm_source = CASE WHEN CAST(:proven AS boolean) THEN evidence_source ELSE NULL END "
                    "WHERE chat_id = :chat_id AND turn_id = :turn_id"
                ),
                {"now": now, "user_id": user_id, "proven": proven, "chat_id": chat_id, "turn_id": turn_id},
            )
            run_id = conn.execute(
                sa.text(
                    "SELECT id FROM agent_runs WHERE session_id = :chat_id AND turn_id = :turn_id "
                    "AND trigger_kind = :chat ORDER BY started_at DESC, id DESC LIMIT 1 FOR UPDATE"
                ),
                {"chat_id": chat_id, "turn_id": turn_id, "chat": CHAT_TRIGGER_KIND},
            ).scalar_one_or_none()
            if run_id is not None:
                set_cancel_flag_on(conn, run_id, user_id, now)
                if proven:
                    confirm_cancel_on(conn, run_id, now)
        return StopRequest(STOP_STOPPED if proven else STOP_REQUESTED, True, run_id)

    def stop_state(self, chat_id: str, turn_id: str) -> str | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT stop_requested_at, stop_confirmed_at, stop_signal_attempts, "
                    "stop_requested_at < now() - make_interval(secs => :expiry) AS expired FROM chat_turns "
                    "WHERE chat_id = :chat_id AND turn_id = :turn_id"
                ),
                {"chat_id": chat_id, "turn_id": turn_id, "expiry": STOP_EXPIRY_SECONDS},
            ).first()
        if row is None or row.stop_requested_at is None:
            return None
        if row.stop_confirmed_at is not None:
            return STOP_STATE_CONFIRMED
        exhausted = row.stop_signal_attempts >= MAX_STOP_ATTEMPTS or bool(row.expired)
        return STOP_STATE_UNCONFIRMED if exhausted else STOP_STATE_REQUESTED

    def claim_unconfirmed_stops(self, limit: int) -> list[dict[str, Any]]:
        with self._engine.begin() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """WITH due AS MATERIALIZED (
                               SELECT chat_id, turn_id FROM chat_turns
                               WHERE stop_requested_at IS NOT NULL AND stop_confirmed_at IS NULL
                                 AND stop_signal_attempts < :max_attempts
                                 AND stop_requested_at > now() - make_interval(secs => :expiry)
                                 AND (exec_state IN ('reserved', 'delivered', 'ambiguous')
                                      OR (exec_state IN ('ended', 'quiesced') AND evidence <> 'verified'))
                                 AND (stop_signalled_at IS NULL
                                      OR stop_signalled_at + make_interval(
                                           secs => LEAST(:base * power(2, GREATEST(stop_signal_attempts - 1, 0)), :cap)) <= now())
                               ORDER BY stop_signalled_at NULLS FIRST, chat_id, turn_id
                               LIMIT :limit
                               FOR UPDATE SKIP LOCKED
                           )
                           UPDATE chat_turns t
                           SET stop_signalled_at = now()
                           FROM due
                           WHERE t.chat_id = due.chat_id AND t.turn_id = due.turn_id
                           RETURNING t.chat_id, t.turn_id, t.stop_signal_attempts AS attempts"""
                    ),
                    {
                        "base": CANCEL_RETRY_BASE_S,
                        "cap": CANCEL_RETRY_MAX_S,
                        "max_attempts": MAX_STOP_ATTEMPTS,
                        "expiry": STOP_EXPIRY_SECONDS,
                        "limit": max(1, int(limit)),
                    },
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def has_unresolved_stops(self, chat_id: str) -> bool:
        with self._engine.connect() as conn:
            found = conn.execute(
                sa.text(
                    "SELECT EXISTS (SELECT 1 FROM chat_turns WHERE chat_id = :chat_id "
                    "AND stop_requested_at IS NOT NULL AND stop_confirmed_at IS NULL "
                    "AND stop_signal_attempts < :max_attempts "
                    "AND stop_requested_at > now() - make_interval(secs => :expiry))"
                ),
                {"chat_id": chat_id, "max_attempts": MAX_STOP_ATTEMPTS, "expiry": STOP_EXPIRY_SECONDS},
            ).scalar_one()
        return bool(found)

    def has_exhausted_stops(self, chat_id: str) -> bool:
        with self._engine.connect() as conn:
            found = conn.execute(
                sa.text(
                    "SELECT EXISTS (SELECT 1 FROM chat_turns WHERE chat_id = :chat_id "
                    "AND stop_requested_at IS NOT NULL AND stop_confirmed_at IS NULL "
                    "AND (stop_signal_attempts >= :max_attempts "
                    "OR stop_requested_at <= now() - make_interval(secs => :expiry)))"
                ),
                {"chat_id": chat_id, "max_attempts": MAX_STOP_ATTEMPTS, "expiry": STOP_EXPIRY_SECONDS},
            ).scalar_one()
        return bool(found)

    def record_stop_attempt(self, chat_id: str, turn_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE chat_turns SET stop_signal_attempts = stop_signal_attempts + 1 "
                    "WHERE chat_id = :chat_id AND turn_id = :turn_id"
                ),
                {"chat_id": chat_id, "turn_id": turn_id},
            )

    def reserve_turn(
        self,
        chat_id: str,
        turn_id: str,
        gateway: str,
        generation: int,
        sandbox_id: str | None,
        user_email: str,
        lease_seconds: float,
    ) -> Reservation:
        with self._engine.begin() as conn:
            _bound(conn, _DISPATCH_STATEMENT_TIMEOUT_MS)
            owner = (
                conn.execute(
                    sa.text(
                        "SELECT owner_gateway, generation, quiesce_generation FROM chat_owner "
                        "WHERE chat_id = :chat_id FOR UPDATE"
                    ),
                    {"chat_id": chat_id},
                )
                .mappings()
                .first()
            )
            if owner is None or owner["owner_gateway"] != gateway or int(owner["generation"]) != generation:
                return Reservation(RESERVATION_FENCED)
            if owner["quiesce_generation"] is not None:
                return Reservation(RESERVATION_QUIESCING)
            conn.execute(
                sa.text(f"UPDATE chat_owner SET lease_expires_at = now() + {_LEASE} WHERE chat_id = :chat_id"),
                {"chat_id": chat_id, "lease": lease_seconds},
            )
            seq = int(
                conn.execute(
                    sa.text("SELECT COALESCE(MAX(seq), 0) + 1 FROM chat_turns WHERE chat_id = :chat_id"),
                    {"chat_id": chat_id},
                ).scalar_one()
            )
            existing = (
                conn.execute(
                    sa.text(
                        "SELECT generation, exec_state, outcome FROM chat_turns "
                        "WHERE chat_id = :chat_id AND turn_id = :turn_id FOR UPDATE"
                    ),
                    {"chat_id": chat_id, "turn_id": turn_id},
                )
                .mappings()
                .first()
            )
            params = {
                "chat_id": chat_id,
                "turn_id": turn_id,
                "seq": seq,
                "generation": generation,
                "sandbox_id": sandbox_id,
                "user_email": user_email,
            }
            if existing is None:
                conn.execute(
                    sa.text(
                        "INSERT INTO chat_turns (chat_id, turn_id, seq, generation, sandbox_id, user_email) "
                        "VALUES (:chat_id, :turn_id, :seq, :generation, :sandbox_id, :user_email)"
                    ),
                    params,
                )
                return Reservation(RESERVATION_OK, seq)
            if existing["outcome"] is None and existing["exec_state"] in OPEN_EXEC_STATES:
                return Reservation(RESERVATION_OPEN_TURN)
            return Reservation(RESERVATION_UNTRACKED)

    def mark_delivered(self, chat_id: str, turn_id: str, owner: str, generation: int) -> bool:
        with self._engine.begin() as conn:
            _bound(conn)
            if not _hold(conn, chat_id, owner, generation):
                return False
            result = conn.execute(
                sa.text(
                    "UPDATE chat_turns SET exec_state = 'delivered', exec_at = now() "
                    "WHERE chat_id = :chat_id AND turn_id = :turn_id AND generation = :generation "
                    f"AND exec_state = 'reserved' AND {_OWNED}"
                ),
                {"chat_id": chat_id, "turn_id": turn_id, "owner": owner, "generation": generation},
            )
        return result.rowcount == 1

    def mark_ambiguous(self, chat_id: str, turn_id: str, owner: str, generation: int) -> bool:
        with self._engine.begin() as conn:
            _bound(conn)
            if not _hold(conn, chat_id, owner, generation):
                return False
            result = conn.execute(
                sa.text(
                    "UPDATE chat_turns SET exec_state = 'ambiguous', exec_at = now() "
                    "WHERE chat_id = :chat_id AND turn_id = :turn_id AND generation = :generation "
                    f"AND exec_state IN ('reserved', 'delivered') AND {_OWNED}"
                ),
                {"chat_id": chat_id, "turn_id": turn_id, "owner": owner, "generation": generation},
            )
        return result.rowcount == 1

    def settle_not_submitted(self, chat_id: str, turn_id: str, owner: str, generation: int) -> bool:
        with self._engine.begin() as conn:
            _bound(conn)
            if not _hold(conn, chat_id, owner, generation):
                return False
            row = conn.execute(
                sa.text(
                    "UPDATE chat_turns SET outcome = 'not_answered', outcome_reason = 'delivery_failed', "
                    f"outcome_at = now(), {_raise_evidence(EVIDENCE_VERIFIED)} "
                    "WHERE chat_id = :chat_id AND turn_id = :turn_id AND generation = :generation "
                    f"AND exec_state = 'reserved' AND outcome IS NULL AND {_OWNED} "
                    "RETURNING stop_requested_at IS NOT NULL AS stopping"
                ),
                {
                    "chat_id": chat_id,
                    "turn_id": turn_id,
                    "owner": owner,
                    "generation": generation,
                    **_evidence_params(EVIDENCE_VERIFIED, "not_submitted"),
                },
            ).first()
            if row is not None and row.stopping:
                _confirm_run_flag(conn, chat_id, turn_id)
        return row is not None

    def record_done(
        self,
        chat_id: str,
        turn_id: str,
        owner: str,
        generation: int,
        *,
        evidence: str,
        evidence_source: str,
        failure_reason: str | None,
    ) -> bool:
        level = EVIDENCE_VERIFIED if evidence == EVIDENCE_VERIFIED else EVIDENCE_UNVERIFIED
        with self._engine.begin() as conn:
            _bound(conn)
            if not _hold(conn, chat_id, owner, generation):
                return False
            row = conn.execute(
                sa.text(
                    "UPDATE chat_turns SET "
                    "exec_state = CASE WHEN exec_state IN ('quiesced', 'ended') THEN exec_state ELSE 'ended' END, "
                    "exec_at = CASE WHEN exec_state IN ('quiesced', 'ended') THEN exec_at ELSE now() END, "
                    "outcome = CASE WHEN outcome IS NULL AND exec_state <> 'ended' "
                    "AND CAST(:failure AS text) IS NOT NULL "
                    "THEN CASE WHEN stop_requested_at IS NOT NULL "
                    "AND CAST(:failure AS text) IN ('cancelled', 'no_answer') "
                    "THEN 'stopped' ELSE 'failed' END ELSE outcome END, "
                    "outcome_reason = CASE WHEN outcome IS NULL AND exec_state <> 'ended' "
                    "AND CAST(:failure AS text) IS NOT NULL "
                    "THEN CASE WHEN stop_requested_at IS NOT NULL "
                    "AND CAST(:failure AS text) IN ('cancelled', 'no_answer') "
                    "THEN 'stopped_by_user' ELSE CAST(:failure AS text) END ELSE outcome_reason END, "
                    "outcome_at = CASE WHEN outcome IS NULL AND exec_state <> 'ended' "
                    "AND CAST(:failure AS text) IS NOT NULL THEN now() ELSE outcome_at END, "
                    f"{_raise_evidence(level)} "
                    "WHERE chat_id = :chat_id AND turn_id = :turn_id AND generation = :generation "
                    f"AND {_OWNED} "
                    "RETURNING stop_requested_at IS NOT NULL AS stopping"
                ),
                {
                    "chat_id": chat_id,
                    "turn_id": turn_id,
                    "owner": owner,
                    "generation": generation,
                    "failure": failure_reason,
                    **_evidence_params(level, evidence_source),
                },
            ).first()
            if row is not None and row.stopping and level == EVIDENCE_VERIFIED:
                _confirm_run_flag(conn, chat_id, turn_id)
        return row is not None

    def record_late_evidence(
        self, chat_id: str, turn_id: str, *, evidence: str, evidence_source: str
    ) -> bool:
        level = EVIDENCE_VERIFIED if evidence == EVIDENCE_VERIFIED else EVIDENCE_UNVERIFIED
        with self._engine.begin() as conn:
            _bound(conn)
            row = conn.execute(
                sa.text(
                    f"UPDATE chat_turns SET {_raise_evidence(level)} "
                    "WHERE chat_id = :chat_id AND turn_id = :turn_id AND exec_state IN ('ended', 'quiesced') "
                    "RETURNING stop_requested_at IS NOT NULL AS stopping"
                ),
                {"chat_id": chat_id, "turn_id": turn_id, **_evidence_params(level, evidence_source)},
            ).first()
            if row is not None and row.stopping and level == EVIDENCE_VERIFIED:
                _confirm_run_flag(conn, chat_id, turn_id)
        return row is not None

    def finalize_outcome(
        self,
        chat_id: str,
        turn_id: str,
        owner: str,
        generation: int,
        *,
        outcome: str,
        reason: str | None,
        message: dict[str, Any] | None,
    ) -> Finalized:
        with self._engine.begin() as conn:
            _bound(conn, 10000)
            held = conn.execute(
                sa.text(
                    "SELECT 1 FROM chat_owner WHERE chat_id = :chat_id AND owner_gateway = :owner "
                    "AND generation = :generation FOR SHARE"
                ),
                {"chat_id": chat_id, "owner": owner, "generation": generation},
            ).first()
            if held is None:
                return Finalized(FINALIZE_FENCED)
            turn = (
                conn.execute(
                    sa.text(
                        "SELECT outcome, assistant_message_id, generation FROM chat_turns "
                        "WHERE chat_id = :chat_id AND turn_id = :turn_id FOR UPDATE"
                    ),
                    {"chat_id": chat_id, "turn_id": turn_id},
                )
                .mappings()
                .first()
            )
            if turn is None or int(turn["generation"]) != generation:
                return Finalized(FINALIZE_UNTRACKED)
            if turn["outcome"] is not None:
                return Finalized(FINALIZE_ALREADY, turn["assistant_message_id"])
            message_id = None
            if message is not None:
                message_id = _gen_id("msg")
                insert_message_on(
                    conn,
                    msg_id=message_id,
                    now=datetime.now(UTC),
                    session_id=chat_id,
                    role="assistant",
                    turn_id=turn_id,
                    sender_email=None,
                    client_msg_id=None,
                    **message,
                )
            conn.execute(
                sa.text(
                    "UPDATE chat_turns SET outcome = :outcome, outcome_reason = :reason, outcome_at = now(), "
                    "assistant_message_id = :message_id WHERE chat_id = :chat_id AND turn_id = :turn_id"
                ),
                {
                    "outcome": outcome,
                    "reason": reason,
                    "message_id": message_id,
                    "chat_id": chat_id,
                    "turn_id": turn_id,
                },
            )
        return Finalized(FINALIZE_APPLIED, message_id)

    def find_abandoned(self, chat_id: str, below_generation: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT sandbox_id, MAX(generation) AS max_generation, MIN(seq) AS first_seq "
                        "FROM chat_turns WHERE chat_id = :chat_id AND generation < :generation "
                        "AND (exec_state NOT IN ('ended', 'quiesced') OR outcome IS NULL) "
                        "GROUP BY sandbox_id ORDER BY MIN(seq)"
                    ),
                    {"chat_id": chat_id, "generation": below_generation},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def open_turn_sandboxes(self, chat_id: str, generation: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT sandbox_id, MAX(generation) AS max_generation, MIN(seq) AS first_seq "
                        "FROM chat_turns WHERE chat_id = :chat_id AND generation <= :generation "
                        "AND (exec_state NOT IN ('ended', 'quiesced') OR outcome IS NULL) "
                        "GROUP BY sandbox_id ORDER BY MIN(seq)"
                    ),
                    {"chat_id": chat_id, "generation": generation},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def recover(
        self,
        chat_id: str,
        gateway: str,
        generation: int,
        sandbox_id: str | None,
        max_turn_generation: int,
        *,
        verified: bool,
        reason: str,
        partials: dict[str, dict[str, Any]] | None = None,
        clear_flag: bool = True,
        stop_turn_id: str | None = None,
    ) -> list[RecoveredTurn] | None:
        level = EVIDENCE_VERIFIED if verified else EVIDENCE_UNVERIFIED
        source = "verified_termination" if verified else "unverified_recovery"
        stopping = stop_turn_id is not None
        recovered: list[RecoveredTurn] = []
        with self._engine.begin() as conn:
            _bound(conn, 10000)
            owner = (
                conn.execute(
                    sa.text(
                        "SELECT owner_gateway, generation, quiesce_generation, quiesce_sandbox_id, "
                        "lease_expires_at > now() AS lease_live "
                        "FROM chat_owner WHERE chat_id = :chat_id FOR UPDATE"
                    ),
                    {"chat_id": chat_id},
                )
                .mappings()
                .first()
            )
            authorized = (
                owner is not None
                and owner["owner_gateway"] == gateway
                and int(owner["generation"]) == generation
                and owner["lease_live"]
                and owner["quiesce_generation"] is not None
                and int(owner["quiesce_generation"]) == generation
                and owner["quiesce_sandbox_id"] == sandbox_id
            )
            if not authorized:
                return None
            turns = (
                conn.execute(
                    sa.text(
                        "SELECT turn_id, exec_state, outcome FROM chat_turns "
                        "WHERE chat_id = :chat_id AND generation <= :max_generation "
                        "AND sandbox_id IS NOT DISTINCT FROM :sandbox_id AND (exec_state <> 'ended' OR outcome IS NULL) "
                        "ORDER BY seq FOR UPDATE"
                    ),
                    {"chat_id": chat_id, "max_generation": max_turn_generation, "sandbox_id": sandbox_id},
                )
                .mappings()
                .all()
            )
            for turn in turns:
                is_target = stopping and turn["turn_id"] == stop_turn_id
                never_written = stopping and turn["exec_state"] == EXEC_RESERVED
                turn_reason = REASON_STOPPED_BY_USER if is_target else reason
                if turn["exec_state"] == EXEC_AMBIGUOUS and not is_target:
                    turn_reason = "delivery_uncertain"
                turn_source = "not_submitted" if never_written and verified else source
                touched = conn.execute(
                    sa.text(
                        "UPDATE chat_turns SET exec_state = CASE WHEN exec_state = 'ended' THEN 'ended' ELSE 'quiesced' END, exec_at = now(), "
                        f"{_raise_evidence(level)} "
                        "WHERE chat_id = :chat_id AND turn_id = :turn_id "
                        "RETURNING stop_requested_at IS NOT NULL AS stopping"
                    ),
                    {"chat_id": chat_id, "turn_id": turn["turn_id"], **_evidence_params(level, turn_source)},
                ).first()
                stop_confirmed = bool(verified and touched is not None and touched.stopping)
                if stop_confirmed:
                    _confirm_run_flag(conn, chat_id, turn["turn_id"])
                if turn["outcome"] is not None:
                    recovered.append(RecoveredTurn(turn["turn_id"], False, None, None, stop_confirmed))
                    continue
                if never_written:
                    conn.execute(
                        sa.text(
                            "UPDATE chat_turns SET outcome = 'not_answered', outcome_reason = :reason, "
                            "outcome_at = now() WHERE chat_id = :chat_id AND turn_id = :turn_id AND outcome IS NULL"
                        ),
                        {"reason": REASON_STOPPED_WITH_PREVIOUS, "chat_id": chat_id, "turn_id": turn["turn_id"]},
                    )
                    recovered.append(RecoveredTurn(turn["turn_id"], True, None, "not_answered", stop_confirmed))
                    continue
                message_id = _gen_id("msg")
                fields = {
                    "content": "",
                    "tool_calls": _interrupted_tool_calls(turn_reason),
                    "parts": None,
                    "tokens_in": None,
                    "tokens_out": None,
                    "cache_read_tokens": None,
                    "cache_creation_tokens": None,
                    "llm_calls": None,
                    "llm_duration_ms": None,
                    "llm_ttfb_ms": None,
                    "model": None,
                }
                fields.update((partials or {}).get(turn["turn_id"]) or {})
                insert_message_on(
                    conn,
                    msg_id=message_id,
                    now=datetime.now(UTC),
                    session_id=chat_id,
                    role="assistant",
                    sender_email=None,
                    turn_id=turn["turn_id"],
                    client_msg_id=None,
                    **fields,
                )
                if is_target:
                    final_outcome = OUTCOME_STOPPED
                elif turn["exec_state"] == EXEC_ENDED:
                    final_outcome = "failed"
                else:
                    final_outcome = "interrupted"
                conn.execute(
                    sa.text(
                        "UPDATE chat_turns SET outcome = :final_outcome, outcome_reason = :reason, "
                        "outcome_at = now(), assistant_message_id = :message_id "
                        "WHERE chat_id = :chat_id AND turn_id = :turn_id AND outcome IS NULL"
                    ),
                    {
                        "final_outcome": final_outcome,
                        "reason": turn_reason,
                        "message_id": message_id,
                        "chat_id": chat_id,
                        "turn_id": turn["turn_id"],
                    },
                )
                recovered.append(RecoveredTurn(turn["turn_id"], True, message_id, final_outcome, stop_confirmed))
            if clear_flag:
                conn.execute(
                    sa.text(
                        "UPDATE chat_owner SET quiesce_generation = NULL, quiesce_sandbox_id = NULL, "
                        "quiesce_started_at = NULL, updated_at = now() WHERE chat_id = :chat_id"
                    ),
                    {"chat_id": chat_id},
                )
            if sandbox_id is not None:
                conn.execute(
                    sa.text(
                        "UPDATE chat_sessions SET sandbox_id = NULL, runner_pid = NULL, "
                        "sandbox_paused_at = NULL, relay_protocol_version = NULL "
                        "WHERE id = :chat_id AND sandbox_id = :sandbox_id"
                    ),
                    {"chat_id": chat_id, "sandbox_id": sandbox_id},
                )
        return recovered

    def list_turns(self, chat_id: str, turn_ids: list[str], limit: int = 50) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT t.turn_id, t.seq, t.generation, t.sandbox_id, t.exec_state, t.outcome, "
                        "t.outcome_reason, t.evidence, t.assistant_message_id, t.stop_requested_at, "
                        "t.stop_confirmed_at, t.stop_signal_attempts, "
                        "(t.stop_requested_at < now() - make_interval(secs => :expiry)) AS stop_expired "
                        "FROM chat_turns t WHERE t.chat_id = :chat_id AND "
                        "(t.turn_id = ANY(CAST(:turn_ids AS text[])) OR t.outcome IS NULL "
                        "OR t.exec_state IN ('reserved', 'delivered', 'ambiguous') "
                        "OR (t.stop_requested_at IS NOT NULL AND t.stop_confirmed_at IS NULL)) "
                        "ORDER BY (t.turn_id = ANY(CAST(:turn_ids AS text[]))) DESC, t.seq LIMIT :limit"
                    ),
                    {"chat_id": chat_id, "turn_ids": list(turn_ids), "limit": limit, "expiry": STOP_EXPIRY_SECONDS},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def fail_unanswered(self, chat_id: str, turn_id: str, owner: str, generation: int, reason: str) -> bool:
        with self._engine.begin() as conn:
            _bound(conn)
            if not _hold(conn, chat_id, owner, generation):
                return False
            result = conn.execute(
                sa.text(
                    "UPDATE chat_turns SET outcome = 'failed', outcome_reason = :reason, outcome_at = now() "
                    "WHERE chat_id = :chat_id AND turn_id = :turn_id AND generation = :generation "
                    "AND outcome IS NULL"
                ),
                {"chat_id": chat_id, "turn_id": turn_id, "generation": generation, "reason": reason},
            )
        return result.rowcount == 1

    def clear_session_refs(self, chat_id: str, owner: str, generation: int) -> bool:
        with self._engine.begin() as conn:
            _bound(conn, 5000)
            if not _hold(conn, chat_id, owner, generation):
                return False
            conn.execute(
                sa.text(
                    "UPDATE chat_sessions SET sandbox_id = NULL, runner_pid = NULL, "
                    "sandbox_paused_at = NULL, relay_protocol_version = NULL WHERE id = :chat_id"
                ),
                {"chat_id": chat_id},
            )
        return True

    def purge_ended(self, older_than_days: float) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "DELETE FROM chat_turns WHERE exec_state IN ('ended', 'quiesced') AND outcome IS NOT NULL "
                    "AND COALESCE(exec_at, created_at) < now() - (CAST(:days AS double precision) * interval '1 day')"
                ),
                {"days": older_than_days},
            )
        return result.rowcount

    def get_turn(self, chat_id: str, turn_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM chat_turns WHERE chat_id = :chat_id AND turn_id = :turn_id"),
                    {"chat_id": chat_id, "turn_id": turn_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row is not None else None
