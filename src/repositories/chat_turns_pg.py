from __future__ import annotations

import secrets
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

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

_DISPATCH_STATEMENT_TIMEOUT_MS = 2000

_LEASE = "(CAST(:lease AS double precision) * interval '1 second')"

_OWNED = (
    "EXISTS (SELECT 1 FROM chat_owner o WHERE o.chat_id = :chat_id "
    "AND o.generation = :generation AND o.owner_gateway = :owner)"
)


def _bound(conn: sa.engine.Connection, milliseconds: int = 2000) -> None:
    conn.execute(sa.text(f"SET LOCAL statement_timeout = {int(milliseconds)}"))
    conn.execute(sa.text(f"SET LOCAL lock_timeout = {int(milliseconds)}"))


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


def _raise_evidence(level: str, source: str) -> str:
    target = 2 if level == EVIDENCE_VERIFIED else 1
    return (
        f"evidence = CASE WHEN {_rank('evidence')} < {target} THEN '{level}' ELSE evidence END, "
        f"evidence_source = CASE WHEN {_rank('evidence')} < {target} THEN '{source}' ELSE evidence_source END, "
        f"evidence_at = CASE WHEN {_rank('evidence')} < {target} THEN now() ELSE evidence_at END"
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


def _gen_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(6)}"


def _interrupted_tool_calls(reason: str) -> list[dict]:
    return [{"interrupted": True, "reason": reason}]


_BOUNDED_ENGINES: dict[str, Engine] = {}
_BOUNDED_ENGINES_LOCK = threading.Lock()


def _bounded_engine(engine: Engine) -> Engine:
    key = engine.url.render_as_string(hide_password=False)
    with _BOUNDED_ENGINES_LOCK:
        bounded = _BOUNDED_ENGINES.get(key)
        if bounded is None:
            bounded = sa.create_engine(
                engine.url,
                future=True,
                pool_size=5,
                max_overflow=5,
                pool_timeout=3,
                pool_pre_ping=True,
                connect_args={"connect_timeout": 3},
            )
            _BOUNDED_ENGINES[key] = bounded
        return bounded


class ChatTurnsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = _bounded_engine(engine)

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
            result = conn.execute(
                sa.text(
                    "UPDATE chat_turns SET outcome = 'not_answered', outcome_reason = 'delivery_failed', "
                    f"outcome_at = now(), {_raise_evidence(EVIDENCE_VERIFIED, 'not_submitted')} "
                    "WHERE chat_id = :chat_id AND turn_id = :turn_id AND generation = :generation "
                    f"AND exec_state = 'reserved' AND outcome IS NULL AND {_OWNED}"
                ),
                {"chat_id": chat_id, "turn_id": turn_id, "owner": owner, "generation": generation},
            )
        return result.rowcount == 1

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
            result = conn.execute(
                sa.text(
                    "UPDATE chat_turns SET "
                    "exec_state = CASE WHEN exec_state = 'quiesced' THEN 'quiesced' ELSE 'ended' END, "
                    "exec_at = CASE WHEN exec_state = 'quiesced' THEN exec_at ELSE now() END, "
                    "outcome = CASE WHEN outcome IS NULL AND CAST(:failure AS text) IS NOT NULL "
                    "THEN 'failed' ELSE outcome END, "
                    "outcome_reason = CASE WHEN outcome IS NULL AND CAST(:failure AS text) IS NOT NULL "
                    "THEN :failure ELSE outcome_reason END, "
                    "outcome_at = CASE WHEN outcome IS NULL AND CAST(:failure AS text) IS NOT NULL "
                    "THEN now() ELSE outcome_at END, "
                    f"{_raise_evidence(level, evidence_source)} "
                    "WHERE chat_id = :chat_id AND turn_id = :turn_id AND generation = :generation "
                    f"AND exec_state <> 'ended' AND {_OWNED}"
                ),
                {
                    "chat_id": chat_id,
                    "turn_id": turn_id,
                    "owner": owner,
                    "generation": generation,
                    "failure": failure_reason,
                },
            )
        return result.rowcount == 1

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
    ) -> list[RecoveredTurn] | None:
        level = EVIDENCE_VERIFIED if verified else EVIDENCE_UNVERIFIED
        source = "verified_termination" if verified else "unverified_recovery"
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
                turn_reason = "delivery_uncertain" if turn["exec_state"] == EXEC_AMBIGUOUS else reason
                conn.execute(
                    sa.text(
                        "UPDATE chat_turns SET exec_state = CASE WHEN exec_state = 'ended' THEN 'ended' ELSE 'quiesced' END, exec_at = now(), "
                        f"{_raise_evidence(level, source)} "
                        "WHERE chat_id = :chat_id AND turn_id = :turn_id"
                    ),
                    {"chat_id": chat_id, "turn_id": turn["turn_id"]},
                )
                if turn["outcome"] is not None:
                    recovered.append(RecoveredTurn(turn["turn_id"], False, None))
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
                conn.execute(
                    sa.text(
                        "UPDATE chat_turns SET outcome = :final_outcome, outcome_reason = :reason, "
                        "outcome_at = now(), assistant_message_id = :message_id "
                        "WHERE chat_id = :chat_id AND turn_id = :turn_id AND outcome IS NULL"
                    ),
                    {
                        "final_outcome": "failed" if turn["exec_state"] == EXEC_ENDED else "interrupted",
                        "reason": turn_reason,
                        "message_id": message_id,
                        "chat_id": chat_id,
                        "turn_id": turn["turn_id"],
                    },
                )
                recovered.append(RecoveredTurn(turn["turn_id"], True, message_id))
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
                        "t.outcome_reason, t.evidence, t.assistant_message_id "
                        "FROM chat_turns t WHERE t.chat_id = :chat_id AND "
                        "(t.turn_id = ANY(CAST(:turn_ids AS text[])) OR t.outcome IS NULL "
                        "OR t.exec_state IN ('reserved', 'delivered', 'ambiguous')) "
                        "ORDER BY t.seq LIMIT :limit"
                    ),
                    {"chat_id": chat_id, "turn_ids": list(turn_ids), "limit": limit},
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
