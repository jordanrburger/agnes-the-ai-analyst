from __future__ import annotations

import json
import re
import secrets
import uuid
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
EXEC_PENDING = "pending"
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
RESERVATION_CONCURRENCY_CAP = "concurrency_cap"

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
ADMISSION_MAX_BYTES = 16384
ADMISSION_MAX_PENDING = 8
ADMISSION_START_SECONDS = 120
ADMISSION_DISPATCH_KEYS = frozenset(
    {"response_format", "artifacts", "selection", "reply_to_run_id", "about", "working_copy", "reply_to"}
)
PENDING_REFUSAL_REASONS = frozenset(
    {
        "agent_access_revoked",
        "companion_access_revoked",
        "session_plugins_changed",
        "session_plugins_unverifiable",
        "agent_deleted",
        "topic_closed",
        "actor_access_revoked",
        "job_session_busy",
        "runner_not_ready",
        "message_missing",
        "admission_disabled",
        "computer_start_failed",
    }
)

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


def _admission_locks(conn: sa.engine.Connection, chat_id: str, sender_email: str) -> None:
    for key in (f"chat-admission-actor:{sender_email.strip().casefold()}", f"chat-turn-seq:{chat_id}"):
        conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key})


def _admission_actor(conn: sa.engine.Connection, chat_id: str, actor_user_id: str) -> str | None:
    session = (
        conn.execute(
            sa.text(
                "SELECT user_email, surface, thread_closed_at, private_since, channel_thread_id FROM chat_sessions "
                "WHERE id = :chat_id FOR UPDATE"
            ),
            {"chat_id": chat_id},
        )
        .mappings()
        .first()
    )
    user = (
        conn.execute(sa.text("SELECT email, active FROM users WHERE id = :actor FOR SHARE"), {"actor": actor_user_id})
        .mappings()
        .first()
    )
    if session is None or user is None or not user["active"] or session["surface"] != "web":
        return None
    if session["thread_closed_at"] is not None or session["channel_thread_id"] is not None:
        return None
    if str(session["user_email"]).casefold() == str(user["email"]).casefold():
        return str(user["email"])
    return None


def _admission_capacity(
    conn: sa.engine.Connection,
    chat_id: str,
    sender_email: str,
    limit: int | None,
    other_active_chat_ids: tuple[str, ...],
    awaiting_answer_chat_ids: tuple[str, ...],
) -> bool:
    if limit is None or limit <= 0:
        return True
    rows = conn.execute(
        sa.text(
            "SELECT t.chat_id, count(*) AS open_turns, bool_or(t.exec_state = 'pending') AS queued "
            "FROM chat_turns t WHERE lower(t.user_email) = lower(:email) "
            "AND (t.exec_state = 'pending' OR (t.exec_state IN ('reserved', 'delivered', 'ambiguous') "
            "AND EXISTS (SELECT 1 FROM chat_owner o WHERE o.chat_id = t.chat_id "
            "AND o.generation = t.generation AND o.lease_expires_at > now()))) GROUP BY t.chat_id"
        ),
        {"email": sender_email},
    ).all()
    awaiting = set(awaiting_answer_chat_ids) - {chat_id}
    active = {row.chat_id for row in rows if row.chat_id not in awaiting or row.queued or row.open_turns > 1}
    active |= set(other_active_chat_ids)
    return chat_id in active or len(active) < limit


def _stop_pending_on(conn: sa.engine.Connection, chat_id: str, turn_id: str, user_id: str) -> None:
    conn.execute(
        sa.text(
            "UPDATE chat_turns SET exec_state = 'ended', exec_at = now(), outcome = 'stopped', "
            "outcome_reason = :reason, outcome_at = now(), evidence = 'verified', "
            "evidence_source = 'not_submitted', evidence_at = now(), "
            "stop_requested_at = COALESCE(stop_requested_at, now()), "
            "stop_requested_by = COALESCE(stop_requested_by, :actor), "
            "stop_confirmed_at = now(), stop_confirm_source = 'not_submitted' "
            "WHERE chat_id = :chat_id AND turn_id = :turn_id"
        ),
        {"chat_id": chat_id, "turn_id": turn_id, "actor": user_id, "reason": REASON_STOPPED_BY_USER},
    )


def _settle_pending_on(conn: sa.engine.Connection, chat_id: str, turn_id: str, reason: str) -> None:
    conn.execute(
        sa.text(
            "UPDATE chat_turns SET exec_state = 'ended', exec_at = now(), outcome = 'not_answered', "
            "outcome_reason = :reason, outcome_at = now(), evidence = 'verified', "
            "evidence_source = 'not_submitted', evidence_at = now() "
            "WHERE chat_id = :chat_id AND turn_id = :turn_id AND exec_state = 'pending' AND outcome IS NULL"
        ),
        {"chat_id": chat_id, "turn_id": turn_id, "reason": reason},
    )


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


@dataclass(frozen=True)
class PendingChatPage:
    chat_ids: list[str]
    cursor: tuple[datetime, str, int] | None


@dataclass(frozen=True)
class Admission:
    status: str
    turn_id: str | None = None
    message_id: str | None = None
    seq: int | None = None
    exec_state: str | None = None
    outcome: str | None = None


@dataclass(frozen=True)
class PendingClaim:
    status: str
    turn_id: str | None = None
    message_id: str | None = None
    sender_email: str | None = None
    content: str | None = None
    admission_payload: dict[str, Any] | None = None
    seq: int | None = None
    outcome_reason: str | None = None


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

    def admit_user_turn(
        self,
        chat_id: str,
        *,
        sender_email: str,
        actor_user_id: str,
        client_msg_id: str,
        content: str,
        request_digest: str,
        admission_payload: dict[str, Any],
        start_deadline_at: datetime,
        max_pending: int,
        concurrency_limit: int | None,
        other_active_chat_ids: tuple[str, ...] = (),
        awaiting_answer_chat_ids: tuple[str, ...] = (),
    ) -> Admission:
        now = datetime.now(UTC)
        if (
            not isinstance(client_msg_id, str)
            or not 1 <= len(client_msg_id) <= 128
            or not client_msg_id.strip()
            or not isinstance(actor_user_id, str)
            or not 1 <= len(actor_user_id) <= 128
            or not isinstance(content, str)
            or not 1 <= len(content) <= 200000
            or not isinstance(request_digest, str)
            or re.fullmatch(r"[0-9a-f]{64}", request_digest) is None
            or not isinstance(admission_payload, dict)
            or not admission_payload.keys() <= ADMISSION_DISPATCH_KEYS
            or not isinstance(start_deadline_at, datetime)
            or start_deadline_at.utcoffset() is None
            or isinstance(max_pending, bool)
            or not 1 <= max_pending <= ADMISSION_MAX_PENDING
        ):
            return Admission("refused")
        envelope = {
            "v": 1,
            "actor_user_id": actor_user_id,
            "client_msg_id": client_msg_id,
            "request_digest": request_digest,
            "dispatch": admission_payload,
            "start_deadline_at": start_deadline_at.astimezone(UTC).isoformat(),
        }
        try:
            encoded = json.dumps(envelope, allow_nan=False)
        except (TypeError, ValueError):
            return Admission("refused")
        if len(encoded.encode()) > ADMISSION_MAX_BYTES:
            return Admission("refused")
        with self._engine.begin() as conn:
            _bound(conn)
            _admission_locks(conn, chat_id, sender_email)
            existing = (
                conn.execute(
                    sa.text(
                        "SELECT t.* FROM chat_turns t WHERE t.chat_id = :chat_id "
                        "AND t.admission_payload->>'client_msg_id' = :client_id FOR UPDATE OF t"
                    ),
                    {"chat_id": chat_id, "client_id": client_msg_id},
                )
                .mappings()
                .first()
            )
            actor_email = _admission_actor(conn, chat_id, actor_user_id)
            if actor_email is None or actor_email.casefold() != sender_email.casefold():
                return Admission("refused")
            if existing is not None:
                receipt = existing["admission_payload"]
                if receipt["actor_user_id"] != actor_user_id or receipt["request_digest"] != request_digest:
                    return Admission("conflict")
                if existing["user_message_id"] is None and existing["exec_state"] == EXEC_PENDING:
                    _settle_pending_on(conn, chat_id, existing["turn_id"], "message_missing")
                    return Admission(
                        "duplicate", existing["turn_id"], None, int(existing["seq"]), EXEC_ENDED, "not_answered"
                    )
                return Admission(
                    "duplicate",
                    existing["turn_id"],
                    existing["user_message_id"],
                    int(existing["seq"]),
                    existing["exec_state"],
                    existing["outcome"],
                )
            legacy = (
                conn.execute(
                    sa.text(
                        "SELECT id, role, content, COALESCE(sender_email, (SELECT user_email FROM chat_sessions "
                        "WHERE id = :chat_id)) AS sender_email, turn_id FROM chat_messages "
                        "WHERE session_id = :chat_id AND client_msg_id = :client_id FOR SHARE"
                    ),
                    {"chat_id": chat_id, "client_id": client_msg_id},
                )
                .mappings()
                .first()
            )
            if legacy is not None:
                if (
                    legacy["role"] != "user"
                    or legacy["content"] != content
                    or str(legacy["sender_email"] or "").casefold() != actor_email.casefold()
                ):
                    return Admission("conflict")
                return Admission("duplicate", legacy["turn_id"], legacy["id"])
            if not 0 < (start_deadline_at - now).total_seconds() <= ADMISSION_START_SECONDS:
                return Admission("refused")
            queued = conn.execute(
                sa.text("SELECT count(*) FROM chat_turns WHERE chat_id = :chat_id AND exec_state = 'pending'"),
                {"chat_id": chat_id},
            ).scalar_one()
            if queued >= max_pending:
                return Admission("queue_full")
            if not _admission_capacity(
                conn, chat_id, actor_email, concurrency_limit, other_active_chat_ids, awaiting_answer_chat_ids
            ):
                return Admission("concurrency_cap")
            seq = int(
                conn.execute(
                    sa.text("SELECT COALESCE(MAX(seq), 0) + 1 FROM chat_turns WHERE chat_id = :chat_id"),
                    {"chat_id": chat_id},
                ).scalar_one()
            )
            turn_id, message_id = str(uuid.uuid4()), _gen_id("msg")
            insert_message_on(
                conn,
                msg_id=message_id,
                now=now,
                session_id=chat_id,
                role="user",
                content=content,
                tool_calls=None,
                parts=None,
                tokens_in=None,
                tokens_out=None,
                cache_read_tokens=None,
                cache_creation_tokens=None,
                llm_calls=None,
                llm_duration_ms=None,
                llm_ttfb_ms=None,
                model=None,
                sender_email=actor_email,
                turn_id=turn_id,
                client_msg_id=client_msg_id,
            )
            conn.execute(
                sa.text(
                    "INSERT INTO chat_turns (chat_id, turn_id, seq, generation, sandbox_id, user_email, "
                    "exec_state, user_message_id, admission_payload) "
                    "VALUES (:chat_id, :turn_id, :seq, NULL, NULL, :email, 'pending', :message_id, CAST(:payload AS jsonb))"
                ),
                {
                    "chat_id": chat_id,
                    "turn_id": turn_id,
                    "seq": seq,
                    "email": actor_email,
                    "message_id": message_id,
                    "payload": encoded,
                },
            )
            conn.execute(sa.text("UPDATE chat_sessions SET archived = FALSE WHERE id = :chat_id"), {"chat_id": chat_id})
            return Admission("accepted", turn_id, message_id, seq, EXEC_PENDING)

    def get_admission_by_client_id(self, chat_id: str, client_msg_id: str, sender_email: str) -> Admission | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT turn_id, user_message_id, seq, exec_state, outcome FROM chat_turns "
                        "WHERE chat_id = :chat_id AND admission_payload->>'client_msg_id' = :client_id "
                        "AND lower(user_email) = lower(:email)"
                    ),
                    {"chat_id": chat_id, "client_id": client_msg_id, "email": sender_email},
                )
                .mappings()
                .first()
            )
        return (
            Admission(
                "duplicate", row["turn_id"], row["user_message_id"], int(row["seq"]), row["exec_state"], row["outcome"]
            )
            if row
            else None
        )

    def list_pending_chats(
        self,
        limit: int = 100,
        *,
        after: tuple[datetime, str, int] | None = None,
        before: datetime | None = None,
    ) -> PendingChatPage:
        conditions = ""
        parameters: dict[str, Any] = {"limit": max(1, min(limit, 100))}
        if after is not None:
            conditions += " AND (created_at, chat_id, seq) > (:after_created, :after_chat, :after_seq)"
            parameters.update(after_created=after[0], after_chat=after[1], after_seq=after[2])
        if before is not None:
            conditions += " AND created_at <= :before"
            parameters["before"] = before
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT chat_id, created_at, seq FROM chat_turns WHERE exec_state = 'pending' "
                        "AND outcome IS NULL" + conditions + " ORDER BY created_at, chat_id, seq LIMIT :limit"
                    ),
                    parameters,
                )
                .mappings()
                .all()
            )
        cursor = (rows[-1]["created_at"], str(rows[-1]["chat_id"]), int(rows[-1]["seq"])) if rows else None
        return PendingChatPage(list(dict.fromkeys(str(row["chat_id"]) for row in rows)), cursor)

    def list_pending_turns(self, chat_id: str, limit: int = ADMISSION_MAX_PENDING) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT turn_id, seq, user_email, user_message_id, admission_payload, created_at FROM chat_turns "
                        "WHERE chat_id = :chat_id AND exec_state = 'pending' AND outcome IS NULL ORDER BY seq LIMIT :limit"
                    ),
                    {"chat_id": chat_id, "limit": max(1, min(limit, ADMISSION_MAX_PENDING))},
                )
                .mappings()
                .all()
            )
        return [dict(row) for row in rows]

    def managed_user_message_ids(self, chat_id: str) -> set[str]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT user_message_id FROM chat_turns WHERE chat_id = :chat_id AND admission_payload IS NOT NULL "
                        "AND user_message_id IS NOT NULL AND (exec_state = 'pending' OR evidence_source = 'not_submitted')"
                    ),
                    {"chat_id": chat_id},
                )
                .scalars()
                .all()
            )
        return set(rows)

    def settle_pending(self, chat_id: str, turn_id: str, *, actor_user_id: str, reason: str) -> bool:
        if reason not in PENDING_REFUSAL_REASONS:
            raise ValueError("Unsupported pending turn refusal")
        with self._engine.begin() as conn:
            _bound(conn)
            row = (
                conn.execute(
                    sa.text(
                        "SELECT exec_state, admission_payload FROM chat_turns WHERE chat_id = :chat_id "
                        "AND turn_id = :turn_id FOR UPDATE"
                    ),
                    {"chat_id": chat_id, "turn_id": turn_id},
                )
                .mappings()
                .first()
            )
            if (
                row is None
                or row["exec_state"] != EXEC_PENDING
                or row["admission_payload"]["actor_user_id"] != actor_user_id
            ):
                return False
            _settle_pending_on(conn, chat_id, turn_id, reason)
        return True

    def claim_pending_for_dispatch(
        self,
        chat_id: str,
        turn_id: str,
        *,
        gateway: str,
        generation: int,
        sandbox_id: str,
        actor_user_id: str,
        refusal_reason: str | None = None,
    ) -> PendingClaim:
        if refusal_reason is not None and refusal_reason not in PENDING_REFUSAL_REASONS:
            raise ValueError("Unsupported pending turn refusal")
        with self._engine.begin() as conn:
            _bound(conn)
            email = conn.execute(
                sa.text("SELECT user_email FROM chat_turns WHERE chat_id = :chat_id AND turn_id = :turn_id"),
                {"chat_id": chat_id, "turn_id": turn_id},
            ).scalar_one_or_none()
            if email is None:
                return PendingClaim("not_pending")
            _admission_locks(conn, chat_id, str(email))
            owner = (
                conn.execute(
                    sa.text(
                        "SELECT owner_gateway, generation, lease_expires_at > now() AS live, quiesce_generation "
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
                or owner["generation"] != generation
                or not owner["live"]
            ):
                return PendingClaim("fenced")
            if owner["quiesce_generation"] is not None:
                return PendingClaim("quiescing")
            row = (
                conn.execute(
                    sa.text("SELECT * FROM chat_turns WHERE chat_id = :chat_id AND turn_id = :turn_id FOR UPDATE"),
                    {"chat_id": chat_id, "turn_id": turn_id},
                )
                .mappings()
                .first()
            )
            if (
                row is None
                or row["admission_payload"] is None
                or row["admission_payload"]["actor_user_id"] != actor_user_id
            ):
                return PendingClaim("refused")
            if row["exec_state"] != EXEC_PENDING or row["outcome"] is not None:
                return PendingClaim("stopped" if row["outcome"] == OUTCOME_STOPPED else "not_pending")
            if row["stop_requested_at"] is not None:
                _stop_pending_on(conn, chat_id, turn_id, actor_user_id)
                return PendingClaim("stopped")
            blocked = conn.execute(
                sa.text(
                    "SELECT 1 FROM chat_turns WHERE chat_id = :chat_id AND turn_id <> :turn_id AND ("
                    "(exec_state IN ('reserved', 'delivered', 'ambiguous') AND generation IS DISTINCT FROM :generation) "
                    "OR (seq < :seq AND (exec_state IN ('pending', 'reserved', 'ambiguous')))) LIMIT 1"
                ),
                {"chat_id": chat_id, "turn_id": turn_id, "generation": generation, "seq": row["seq"]},
            ).first()
            if blocked is not None:
                return PendingClaim("not_head")
            session_sandbox = conn.execute(
                sa.text("SELECT sandbox_id FROM chat_sessions WHERE id = :chat_id FOR UPDATE"),
                {"chat_id": chat_id},
            ).scalar_one_or_none()
            if not sandbox_id or session_sandbox != sandbox_id:
                return PendingClaim("fenced")
            actor_email = _admission_actor(conn, chat_id, actor_user_id)
            message = (
                conn.execute(
                    sa.text("SELECT * FROM chat_messages WHERE id = :message_id FOR SHARE"),
                    {"message_id": row["user_message_id"]},
                )
                .mappings()
                .first()
            )
            reason = refusal_reason
            if reason is None and (actor_email is None or actor_email.casefold() != str(row["user_email"]).casefold()):
                reason = "actor_access_revoked"
            elif reason is None and (
                message is None
                or message["session_id"] != chat_id
                or message["role"] != "user"
                or message["turn_id"] != turn_id
                or str(message["sender_email"] or "").casefold() != str(actor_email).casefold()
            ):
                reason = "message_missing"
            expired = datetime.fromisoformat(row["admission_payload"]["start_deadline_at"]) <= datetime.now(UTC)
            if reason is not None or expired:
                reason = reason or "runner_not_ready"
                _settle_pending_on(conn, chat_id, turn_id, reason)
                return PendingClaim(
                    "expired" if expired and reason == "runner_not_ready" else "refused", outcome_reason=reason
                )
            assert message is not None
            conn.execute(
                sa.text(
                    "UPDATE chat_turns SET exec_state = 'reserved', generation = :generation, sandbox_id = :sandbox_id "
                    "WHERE chat_id = :chat_id AND turn_id = :turn_id AND exec_state = 'pending' AND outcome IS NULL"
                ),
                {"chat_id": chat_id, "turn_id": turn_id, "generation": generation, "sandbox_id": sandbox_id},
            )
            return PendingClaim(
                "claimed",
                turn_id,
                row["user_message_id"],
                str(row["user_email"]),
                str(message["content"]),
                dict(row["admission_payload"]),
                int(row["seq"]),
            )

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
        from src.repositories.copilot_background_runs_pg import children_pending_on, lock_root_on, mark_parent_stop_on

        with self._engine.begin() as conn:
            _bound(conn)
            lock_root_on(conn, chat_id)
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
            if turn["outcome"] is None or turn["stop_requested_at"] is not None:
                mark_parent_stop_on(conn, chat_id, turn_id, user_id)
            if turn["exec_state"] == EXEC_PENDING and turn["outcome"] is None:
                _stop_pending_on(conn, chat_id, turn_id, user_id)
                return StopRequest(STOP_STOPPED, True)
            if turn["stop_requested_at"] is not None:
                if turn["stop_confirmed_at"] is not None:
                    return StopRequest(STOP_REQUESTED if children_pending_on(conn, chat_id, turn_id) else STOP_STOPPED)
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
            children_pending = children_pending_on(conn, chat_id, turn_id)
        return StopRequest(STOP_STOPPED if proven and not children_pending else STOP_REQUESTED, True, run_id)

    def stop_state(self, chat_id: str, turn_id: str) -> str | None:
        from src.repositories.copilot_background_runs_pg import children_pending_on

        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT stop_requested_at, stop_confirmed_at, stop_signal_attempts, "
                    "stop_requested_at < now() - make_interval(secs => :expiry) AS expired FROM chat_turns "
                    "WHERE chat_id = :chat_id AND turn_id = :turn_id"
                ),
                {"chat_id": chat_id, "turn_id": turn_id, "expiry": STOP_EXPIRY_SECONDS},
            ).first()
            children_pending = children_pending_on(conn, chat_id, turn_id)
        if row is None or row.stop_requested_at is None:
            return None
        if row.stop_confirmed_at is not None and not children_pending:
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

    def has_unconfirmed_stops(self, chat_id: str) -> bool:
        with self._engine.connect() as conn:
            found = conn.execute(
                sa.text(
                    "SELECT EXISTS (SELECT 1 FROM chat_turns WHERE chat_id = :chat_id "
                    "AND stop_requested_at IS NOT NULL AND stop_confirmed_at IS NULL)"
                ),
                {"chat_id": chat_id},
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
        *,
        concurrency_limit: int | None = None,
        other_active_chat_ids: tuple[str, ...] = (),
        awaiting_answer_chat_ids: tuple[str, ...] = (),
    ) -> Reservation:
        with self._engine.begin() as conn:
            _bound(conn, _DISPATCH_STATEMENT_TIMEOUT_MS)
            _admission_locks(conn, chat_id, user_email)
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
                if not _admission_capacity(
                    conn, chat_id, user_email, concurrency_limit, other_active_chat_ids, awaiting_answer_chat_ids
                ):
                    return Reservation(RESERVATION_CONCURRENCY_CAP)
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

    def record_late_evidence(self, chat_id: str, turn_id: str, *, evidence: str, evidence_source: str) -> bool:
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
            if turn is None or turn["generation"] is None or int(turn["generation"]) != generation:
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
                        "FROM chat_turns WHERE chat_id = :chat_id AND generation < :generation AND exec_state <> 'pending' "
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
                        "FROM chat_turns WHERE chat_id = :chat_id AND generation <= :generation AND exec_state <> 'pending' "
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
                        "WHERE chat_id = :chat_id AND generation <= :max_generation AND exec_state <> 'pending' "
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
        from src.repositories.copilot_background_runs_pg import children_pending_on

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
            result = [dict(r) for r in rows]
            for row in result:
                if row["stop_requested_at"] is not None and children_pending_on(conn, chat_id, row["turn_id"]):
                    row["stop_confirmed_at"] = None
        return result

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
        from src.repositories.copilot_background_runs_pg import children_pending_on

        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM chat_turns WHERE chat_id = :chat_id AND turn_id = :turn_id"),
                    {"chat_id": chat_id, "turn_id": turn_id},
                )
                .mappings()
                .first()
            )
            result = dict(row) if row is not None else None
            if (
                result is not None
                and result["stop_requested_at"] is not None
                and children_pending_on(conn, chat_id, turn_id)
            ):
                result["stop_confirmed_at"] = None
        return result
