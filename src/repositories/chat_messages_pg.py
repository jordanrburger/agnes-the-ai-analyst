"""Postgres-backed chat-message repository.

Mirrors the ``chat_messages`` operations of
``app/chat/persistence.py::ChatRepository``. Returns ``app.chat.types``
dataclasses so ChatRepository can delegate transparently.

On Postgres the parent ``chat_sessions`` rollup columns
(``message_count`` / ``last_message_at``) ARE maintained on append — the
DuckDB 1.5.3 FK+index false-violation bug that forced read-time derivation
does not apply here.
"""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timezone
from typing import Optional

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from app.chat.types import ChatMessage, ConversationHead, DuplicateClientMessage
from src.brain_testing.context import stamp_value


class TopicClosedOnAdmission(RuntimeError):
    pass


def _gen_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(6)}"


def _decode_json_column(value):
    # JSONB columns deserialize to Python objects already; tolerate str too.
    # Shared by `tool_calls` and `parts` — both are whole-value JSON columns.
    if value is None:
        return None
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return None
    return value


def insert_message_on(
    conn: sa.engine.Connection,
    *,
    msg_id: str,
    now: datetime,
    session_id: str,
    role: str,
    content: str,
    tool_calls: Optional[list[dict]],
    parts: Optional[list[dict]],
    tokens_in: Optional[int],
    tokens_out: Optional[int],
    cache_read_tokens: Optional[int],
    cache_creation_tokens: Optional[int],
    llm_calls: Optional[int],
    llm_duration_ms: Optional[int],
    llm_ttfb_ms: Optional[int],
    model: Optional[str],
    sender_email: Optional[str],
    turn_id: Optional[str],
    client_msg_id: Optional[str],
    spend_usd: Optional[float] = None,
    sender_agent_id: Optional[str] = None,
    sender_session_id: Optional[str] = None,
    copied_from_message_id: Optional[str] = None,
) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO chat_messages "
            "(id, session_id, role, content, tool_calls, parts, tokens_in, "
            "tokens_out, cache_read_tokens, cache_creation_tokens, "
            "llm_calls, llm_duration_ms, llm_ttfb_ms, spend_usd, "
            "model, sender_email, turn_id, client_msg_id, sender_agent_id, sender_session_id, copied_from_message_id, created_at, test_run_id) "
            "VALUES (:id, :session_id, :role, :content, "
            "CAST(:tool_calls AS JSONB), CAST(:parts AS JSONB), "
            ":tokens_in, :tokens_out, :cache_read_tokens, :cache_creation_tokens, "
            ":llm_calls, :llm_duration_ms, :llm_ttfb_ms, :spend_usd, "
            ":model, :sender_email, :turn_id, :client_msg_id, :sender_agent_id, :sender_session_id, "
            ":copied_from_message_id, :created_at, :test_run_id)"
        ),
        {
            "id": msg_id,
            "session_id": session_id,
            "role": role,
            "content": content,
            "tool_calls": json.dumps(tool_calls) if tool_calls else None,
            "parts": json.dumps(parts) if parts else None,
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "cache_read_tokens": cache_read_tokens,
            "cache_creation_tokens": cache_creation_tokens,
            "llm_calls": llm_calls,
            "llm_duration_ms": llm_duration_ms,
            "llm_ttfb_ms": llm_ttfb_ms,
            "spend_usd": spend_usd,
            "model": model,
            "sender_email": sender_email,
            "turn_id": turn_id,
            "client_msg_id": client_msg_id,
            "sender_agent_id": sender_agent_id,
            "sender_session_id": sender_session_id,
            "copied_from_message_id": copied_from_message_id,
            "created_at": now,
            "test_run_id": stamp_value(),
        },
    )
    conn.execute(
        sa.text(
            "UPDATE chat_sessions SET message_count = message_count + 1, last_message_at = :now WHERE id = :session_id"
        ),
        {"now": now, "session_id": session_id},
    )


class ChatMessagePgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def append_message(
        self,
        *,
        session_id: str,
        role: str,
        content: str,
        tool_calls: Optional[list[dict]] = None,
        parts: Optional[list[dict]] = None,
        tokens_in: Optional[int] = None,
        tokens_out: Optional[int] = None,
        cache_read_tokens: Optional[int] = None,
        cache_creation_tokens: Optional[int] = None,
        llm_calls: Optional[int] = None,
        llm_duration_ms: Optional[int] = None,
        llm_ttfb_ms: Optional[int] = None,
        model: Optional[str] = None,
        sender_email: Optional[str] = None,
        turn_id: Optional[str] = None,
        client_msg_id: Optional[str] = None,
        spend_usd: Optional[float] = None,
        sender_agent_id: Optional[str] = None,
        sender_session_id: Optional[str] = None,
    ) -> ChatMessage:
        msg_id = _gen_id("msg")
        now = datetime.now(timezone.utc)
        try:
            self._insert_message(
                msg_id=msg_id,
                now=now,
                session_id=session_id,
                role=role,
                content=content,
                tool_calls=tool_calls,
                parts=parts,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                cache_read_tokens=cache_read_tokens,
                cache_creation_tokens=cache_creation_tokens,
                llm_calls=llm_calls,
                llm_duration_ms=llm_duration_ms,
                llm_ttfb_ms=llm_ttfb_ms,
                model=model,
                sender_email=sender_email,
                turn_id=turn_id,
                client_msg_id=client_msg_id,
                spend_usd=spend_usd,
                sender_agent_id=sender_agent_id,
                sender_session_id=sender_session_id,
            )
        except sa.exc.IntegrityError as exc:
            # The partial unique index of migration 0133: this submit id
            # already has its row in this session. Typed, so the manager can
            # drop the submit as a duplicate instead of failing the send.
            if client_msg_id and "uq_chat_messages_session_client_msg_id" in str(exc.orig):
                raise DuplicateClientMessage(session_id, client_msg_id) from exc
            raise
        return ChatMessage(
            id=msg_id,
            session_id=session_id,
            role=role,
            content=content,
            tool_calls=tool_calls,
            parts=parts,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cache_read_tokens=cache_read_tokens,
            cache_creation_tokens=cache_creation_tokens,
            llm_calls=llm_calls,
            llm_duration_ms=llm_duration_ms,
            llm_ttfb_ms=llm_ttfb_ms,
            model=model,
            sender_email=sender_email,
            turn_id=turn_id,
            client_msg_id=client_msg_id,
            sender_agent_id=sender_agent_id,
            sender_session_id=sender_session_id,
            created_at=now,
        )

    def _insert_message(
        self,
        *,
        msg_id: str,
        now: datetime,
        session_id: str,
        role: str,
        content: str,
        tool_calls: Optional[list[dict]],
        parts: Optional[list[dict]],
        tokens_in: Optional[int],
        tokens_out: Optional[int],
        cache_read_tokens: Optional[int],
        cache_creation_tokens: Optional[int],
        llm_calls: Optional[int],
        llm_duration_ms: Optional[int],
        llm_ttfb_ms: Optional[int],
        model: Optional[str],
        sender_email: Optional[str],
        turn_id: Optional[str],
        client_msg_id: Optional[str],
        spend_usd: Optional[float],
        sender_agent_id: Optional[str] = None,
        sender_session_id: Optional[str] = None,
    ) -> None:
        with self._engine.begin() as conn:
            if role == "user":
                self._refuse_closed_topic(conn, session_id)
            insert_message_on(
                conn,
                msg_id=msg_id,
                now=now,
                session_id=session_id,
                role=role,
                content=content,
                tool_calls=tool_calls,
                parts=parts,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                cache_read_tokens=cache_read_tokens,
                cache_creation_tokens=cache_creation_tokens,
                llm_calls=llm_calls,
                llm_duration_ms=llm_duration_ms,
                llm_ttfb_ms=llm_ttfb_ms,
                model=model,
                sender_email=sender_email,
                turn_id=turn_id,
                client_msg_id=client_msg_id,
                spend_usd=spend_usd,
                sender_agent_id=sender_agent_id,
                sender_session_id=sender_session_id,
            )

    @staticmethod
    def _refuse_closed_topic(conn, session_id: str) -> None:
        kind = conn.execute(
            sa.text("SELECT agent_thread FROM chat_sessions WHERE id = :id"), {"id": session_id}
        ).scalar()
        if kind != "topic":
            return
        closed = conn.execute(
            sa.text("SELECT thread_closed_at FROM chat_sessions WHERE id = :id FOR UPDATE"), {"id": session_id}
        ).scalar()
        if closed is not None:
            raise TopicClosedOnAdmission("topic_closed")

    def update_steering_outcome(
        self, session_id: str, message_id: str, turn_id: str, client_msg_id: str, status: str, reason: str | None = None
    ) -> dict | None:
        from app.chat.steering_state import transition_steering

        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT parts FROM chat_messages WHERE session_id = :s AND id = :m AND role = 'user' FOR UPDATE"
                ),
                {"s": session_id, "m": message_id},
            ).first()
            if row is None:
                return None
            changed = transition_steering(_decode_json_column(row[0]), turn_id, client_msg_id, status, reason)
            if changed is None:
                return None
            parts, outcome = changed
            conn.execute(
                sa.text("UPDATE chat_messages SET parts = CAST(:parts AS JSONB) WHERE id = :m"),
                {"parts": json.dumps(parts), "m": message_id},
            )
            return outcome

    def list_messages(self, session_id: str, *, after_id: Optional[str] = None, limit: int = 500) -> list[ChatMessage]:
        return self._select_page(session_id, turn_id=None, after_id=after_id, limit=limit)

    def list_messages_for_turn(
        self, session_id: str, turn_id: str, *, after_id: str | None = None, limit: int = 500
    ) -> list[ChatMessage]:
        return self._select_page(session_id, turn_id=turn_id, after_id=after_id, limit=limit)

    def turn_has_message(self, session_id: str, turn_id: str, message_id: str) -> bool:
        if not session_id or not turn_id or not message_id:
            return False
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT 1 FROM chat_messages WHERE id = :id AND session_id = :s AND turn_id = :t"),
                {"id": message_id, "s": session_id, "t": turn_id},
            ).first()
        return row is not None

    def _select_page(
        self, session_id: str, *, turn_id: str | None, after_id: str | None, limit: int
    ) -> list[ChatMessage]:
        with self._engine.connect() as conn:
            cutoff = None
            cutoff_id = None
            if after_id:
                # Scoped to THIS session — see the DuckDB sibling: a foreign
                # id used to resolve another conversation's timestamp and
                # apply it as this conversation's lower bound.
                cutoff = conn.execute(
                    sa.text("SELECT created_at FROM chat_messages WHERE id = :id AND session_id = :session_id"),
                    {"id": after_id, "session_id": session_id},
                ).scalar()
                if cutoff is not None:
                    cutoff_id = after_id
            sql = (
                "SELECT id, session_id, role, content, tool_calls, parts, tokens_in, "
                "tokens_out, cache_read_tokens, cache_creation_tokens, "
                "llm_calls, llm_duration_ms, llm_ttfb_ms, "
                "model, sender_email, turn_id, client_msg_id, sender_agent_id, sender_session_id, "
                "copied_from_message_id, created_at FROM chat_messages "
                "WHERE session_id = :session_id"
            )
            params: dict = {"session_id": session_id}
            if turn_id is not None:
                sql += " AND turn_id = :turn_id"
                params["turn_id"] = turn_id
            if cutoff is not None:
                # See the DuckDB sibling (app/chat/persistence.py::ChatRepository
                # .list_messages) for why ``created_at`` alone is not enough: a
                # tie at the page boundary needs the row id as a tiebreaker so
                # the cursor position is representable INSIDE the tie, not just
                # "after this timestamp".
                sql += " AND (created_at > :cutoff OR (created_at = :cutoff AND id > :cutoff_id))"
                params["cutoff"] = cutoff
                params["cutoff_id"] = cutoff_id
            sql += " ORDER BY created_at ASC, id ASC LIMIT :limit"
            params["limit"] = limit
            rows = conn.execute(sa.text(sql), params).mappings().all()
        return [
            ChatMessage(
                id=r["id"],
                session_id=r["session_id"],
                role=r["role"],
                content=r["content"],
                tool_calls=_decode_json_column(r["tool_calls"]),
                parts=_decode_json_column(r["parts"]),
                tokens_in=r["tokens_in"],
                tokens_out=r["tokens_out"],
                cache_read_tokens=r["cache_read_tokens"],
                cache_creation_tokens=r["cache_creation_tokens"],
                llm_calls=r["llm_calls"],
                llm_duration_ms=r["llm_duration_ms"],
                llm_ttfb_ms=r["llm_ttfb_ms"],
                model=r["model"],
                sender_email=r["sender_email"],
                turn_id=r["turn_id"],
                client_msg_id=r["client_msg_id"],
                sender_agent_id=r["sender_agent_id"],
                sender_session_id=r["sender_session_id"],
                copied_from_message_id=r["copied_from_message_id"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def list_recent_messages(self, session_id: str, *, limit: int = 500) -> list[ChatMessage]:
        """Newest-first slice of the conversation — the counterpart to
        ``list_messages``'s oldest-first ``LIMIT``. A caller that only cares
        about the tail of a long conversation (redelivering the pending
        question, building a restore transcript) must use this, not
        ``list_messages``: that method's ``ORDER BY created_at ASC LIMIT``
        returns the OLDEST ``limit`` rows, so for a chat past ``limit``
        messages its last element is nowhere near the actual latest turn."""
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT id, session_id, role, content, tool_calls, parts, tokens_in, "
                        "tokens_out, cache_read_tokens, cache_creation_tokens, "
                        "llm_calls, llm_duration_ms, llm_ttfb_ms, "
                        "model, sender_email, turn_id, client_msg_id, sender_agent_id, sender_session_id, created_at FROM chat_messages "
                        "WHERE session_id = :session_id ORDER BY created_at DESC LIMIT :limit"
                    ),
                    {"session_id": session_id, "limit": limit},
                )
                .mappings()
                .all()
            )
        return [
            ChatMessage(
                id=r["id"],
                session_id=r["session_id"],
                role=r["role"],
                content=r["content"],
                tool_calls=_decode_json_column(r["tool_calls"]),
                parts=_decode_json_column(r["parts"]),
                tokens_in=r["tokens_in"],
                tokens_out=r["tokens_out"],
                cache_read_tokens=r["cache_read_tokens"],
                cache_creation_tokens=r["cache_creation_tokens"],
                llm_calls=r["llm_calls"],
                llm_duration_ms=r["llm_duration_ms"],
                llm_ttfb_ms=r["llm_ttfb_ms"],
                model=r["model"],
                sender_email=r["sender_email"],
                turn_id=r["turn_id"],
                client_msg_id=r["client_msg_id"],
                sender_agent_id=r["sender_agent_id"],
                sender_session_id=r["sender_session_id"],
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def count_agent_messages_since(self, session_id: str, since: datetime) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text(
                        "SELECT COUNT(*) FROM chat_messages WHERE session_id = :session_id "
                        "AND sender_agent_id IS NOT NULL AND created_at >= :since"
                    ),
                    {"session_id": session_id, "since": since},
                ).scalar()
                or 0
            )

    def get_message_by_client_msg_id(self, session_id: str, client_msg_id: str) -> Optional[ChatMessage]:
        """The user row a web submit landed as, or ``None`` while it has not
        (migration 0133). What tells a CONFIRMED duplicate — the row exists —
        from a claim merely held by a producer still mid-insert (Devin Review
        on #2701, round 10)."""
        with self._engine.connect() as conn:
            r = (
                conn.execute(
                    sa.text(
                        "SELECT id, session_id, role, content, tool_calls, parts, tokens_in, "
                        "tokens_out, cache_read_tokens, cache_creation_tokens, "
                        "llm_calls, llm_duration_ms, llm_ttfb_ms, "
                        "model, sender_email, turn_id, client_msg_id, sender_agent_id, sender_session_id, created_at FROM chat_messages "
                        "WHERE session_id = :session_id AND client_msg_id = :client_msg_id LIMIT 1"
                    ),
                    {"session_id": session_id, "client_msg_id": client_msg_id},
                )
                .mappings()
                .first()
            )
        if r is None:
            return None
        return ChatMessage(
            id=r["id"],
            session_id=r["session_id"],
            role=r["role"],
            content=r["content"],
            tool_calls=_decode_json_column(r["tool_calls"]),
            parts=_decode_json_column(r["parts"]),
            tokens_in=r["tokens_in"],
            tokens_out=r["tokens_out"],
            cache_read_tokens=r["cache_read_tokens"],
            cache_creation_tokens=r["cache_creation_tokens"],
            llm_calls=r["llm_calls"],
            llm_duration_ms=r["llm_duration_ms"],
            llm_ttfb_ms=r["llm_ttfb_ms"],
            model=r["model"],
            sender_email=r["sender_email"],
            turn_id=r["turn_id"],
            client_msg_id=r["client_msg_id"],
            sender_agent_id=r["sender_agent_id"],
            sender_session_id=r["sender_session_id"],
            created_at=r["created_at"],
        )

    def get_first_user_message(self, chat_id: str) -> Optional[str]:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT content FROM chat_messages "
                    "WHERE session_id = :id AND role = 'user' AND copied_from_message_id IS NULL "
                    "ORDER BY created_at ASC LIMIT 1"
                ),
                {"id": chat_id},
            ).first()
        return row[0] if row else None

    def session_total_tokens(self, session_id: str) -> int:
        """Tokens charged against this session's ``max_session_tokens`` cap.

        Counts ``tokens_in + tokens_out + cache_creation_tokens``, the same
        definition ``src.llm_pricing.budget_tokens`` states and the agent
        ``token_budget_monthly`` path already used
        (``llm_usage.usage_breakdown_for_month``): a cache WRITE is real
        input the model was billed ~1.25x for, so leaving it out let a
        session that keeps re-warming a large prefix run past its cap.
        ``cache_read_tokens`` stays excluded on every budget surface —
        heavily discounted, informational only.
        """
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT COALESCE(SUM(COALESCE(tokens_in, 0) + "
                    "COALESCE(tokens_out, 0) + COALESCE(cache_creation_tokens, 0)), 0) "
                    "FROM chat_messages WHERE session_id = :id"
                ),
                {"id": session_id},
            ).scalar()
        return int(row or 0)

    def daily_usage_by_model(self, user_email: str) -> list[dict]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT m.model, "
                    "COALESCE(SUM(m.tokens_in) FILTER (WHERE m.spend_usd IS NULL), 0), "
                    "COALESCE(SUM(m.tokens_out) FILTER (WHERE m.spend_usd IS NULL), 0), "
                    "COALESCE(SUM(m.cache_read_tokens) FILTER (WHERE m.spend_usd IS NULL), 0), "
                    "COALESCE(SUM(m.cache_creation_tokens) FILTER (WHERE m.spend_usd IS NULL), 0), "
                    "COALESCE(SUM(m.spend_usd), 0) "
                    "FROM chat_messages m "
                    "JOIN chat_sessions s ON m.session_id = s.id "
                    "WHERE (s.user_email = :ue OR (s.channel_thread_id IS NOT NULL AND EXISTS ("
                    "SELECT 1 FROM chat_channel_turns t JOIN users u ON u.id = t.actor_user_id "
                    "WHERE t.id = m.turn_id AND lower(u.email) = lower(:ue)))) "
                    "AND DATE_TRUNC('day', m.created_at) = "
                    "DATE_TRUNC('day', CURRENT_TIMESTAMP) "
                    "GROUP BY m.model"
                ),
                {"ue": user_email},
            ).all()
        return [
            {
                "model": row[0],
                "tokens_in": int(row[1] or 0),
                "tokens_out": int(row[2] or 0),
                "cache_read_tokens": int(row[3] or 0),
                "cache_creation_tokens": int(row[4] or 0),
                "spend_usd": float(row[5] or 0),
            }
            for row in rows
        ]

    def cost_breakdown(
        self,
        *,
        since: Optional[datetime] = None,
        user_email: Optional[str] = None,
        session_id: Optional[str] = None,
        limit: Optional[int] = 50,
    ) -> list[dict]:
        """Per-(session, model) token sums, newest session activity first —
        the measured input for "what did this workflow actually cost".

        One row per ``(session_id, model)`` pair so a session that switched
        models is priced per model rather than averaged into one wrong rate.
        ``cache_recorded_messages`` counts assistant rows that actually
        carry a cache figure: it is what lets a caller distinguish "this
        session used no cache" from "this session predates the columns, or
        ran on the frozen DuckDB backend that has none" — reporting the
        second as a measured zero is how a cache-blind cost comparison gets
        published as fact.

        ``session_id`` narrows to one session — the self-service session-cost
        route's use (``GET /api/chat/sessions/{chat_id}/cost``), which has
        already checked the caller owns that session before calling here, so
        this filter alone is not an authorization boundary.

        ``limit`` caps the (session, model) GROUPS, applied after the
        ``GROUP BY``, and ``None`` removes the cap. A cap is right for the
        admin readout, which shows the newest N sessions of a window and says
        so; it is wrong for a caller reporting ONE conversation's lifetime
        total, where dropping the oldest groups understates the total with
        nothing marking the truncation (Devin review on PR #2562). ``None``
        is legal only together with ``session_id``, which bounds the result
        to one conversation's models — uncapped across every session is a
        table scan, not a readout.

        The same row carries the session's measured LLM latency —
        ``llm_calls`` / ``llm_duration_ms`` / ``llm_ttfb_ms`` summed over its
        assistant messages — with ``timing_recorded_messages`` playing the
        role ``cache_recorded_messages`` plays for the cache figures: a
        message written before migration 0117, or by a turn whose
        completions never transited the broker, has no timing, and that is
        "unknown", not "instant".
        """
        if limit is None and session_id is None:
            raise ValueError("cost_breakdown(limit=None) requires session_id — see the note on `limit` above")
        clauses = ["m.role = 'assistant'"]
        params: dict = {} if limit is None else {"limit": limit}
        if since is not None:
            clauses.append("m.created_at >= :since")
            params["since"] = since
        if user_email is not None:
            clauses.append("s.user_email = :ue")
            params["ue"] = user_email
        if session_id is not None:
            clauses.append("m.session_id = :session_id")
            params["session_id"] = session_id
        where = " AND ".join(clauses)
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "WITH scoped AS (SELECT m.*, s.user_email FROM chat_messages m "
                        "JOIN chat_sessions s ON m.session_id = s.id "
                        f"WHERE {where}), selected AS ("
                        "SELECT session_id, model, MAX(created_at) AS last_message_at FROM scoped "
                        "GROUP BY session_id, model ORDER BY last_message_at DESC"
                        + ("" if limit is None else " LIMIT :limit")
                        + "), marked AS (SELECT m.*, CASE WHEN m.turn_id IS NOT NULL AND (m.model IN ('mixed','routed') OR EXISTS ("
                        "SELECT 1 FROM llm_call_intents i WHERE i.session_id = m.session_id AND i.turn_id = m.turn_id "
                        "UNION ALL SELECT 1 FROM audit_log a WHERE a.action = 'copilot.model_selected' "
                        "AND a.resource = 'chat:' || m.session_id AND a.params->>'schema_version' = '1' "
                        "AND a.params->>'session_id' = m.session_id AND a.params->>'turn_id' = m.turn_id "
                        "AND a.params->>'policy_source' IN ('auto', 'fixed') AND COALESCE(a.params->>'call_id', '') <> ''"
                        ")) THEN m.turn_id END AS routed_turn_id FROM scoped m JOIN selected g "
                        "ON g.session_id = m.session_id AND g.model IS NOT DISTINCT FROM m.model) "
                        "SELECT m.session_id, m.user_email, m.model, m.routed_turn_id, "
                        "COUNT(*) AS messages, "
                        "COUNT(m.cache_read_tokens) AS cache_recorded_messages, "
                        "COALESCE(SUM(m.tokens_in), 0) AS tokens_in, "
                        "COALESCE(SUM(m.tokens_out), 0) AS tokens_out, "
                        "COALESCE(SUM(m.cache_read_tokens), 0) AS cache_read_tokens, "
                        "COALESCE(SUM(m.cache_creation_tokens), 0) AS cache_creation_tokens, "
                        "COUNT(m.llm_duration_ms) AS timing_recorded_messages, "
                        "COALESCE(SUM(m.llm_calls), 0) AS llm_calls, "
                        "COALESCE(SUM(m.llm_duration_ms), 0) AS llm_duration_ms, "
                        "COALESCE(SUM(m.llm_ttfb_ms), 0) AS llm_ttfb_ms, "
                        "MAX(m.llm_ttfb_ms) AS turn_llm_ttfb_ms, "
                        "MAX(m.llm_calls) AS turn_timing_calls, "
                        "MAX(m.created_at) AS last_message_at "
                        "FROM marked m "
                        "GROUP BY m.session_id, m.user_email, m.model, m.routed_turn_id "
                        "ORDER BY last_message_at DESC"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
            from src.repositories.llm_calls_pg import _routed_turns_calls
            from src.routed_usage import summarize_routed_usage

            calls = _routed_turns_calls(
                conn, [(row["session_id"], row["routed_turn_id"]) for row in rows if row["routed_turn_id"] is not None]
            )
            out: list[dict] = []
            seen: set[tuple[str, str]] = set()
            for raw in rows:
                row = dict(raw)
                turn_id = row.pop("routed_turn_id")
                turn_ttfb = row.pop("turn_llm_ttfb_ms")
                turn_timing_calls = row.pop("turn_timing_calls")
                if turn_id is None:
                    out.append(row)
                    continue
                key = (row["session_id"], turn_id)
                if key in seen:
                    continue
                seen.add(key)
                routed = summarize_routed_usage(calls.get(key, []))
                if routed is None:
                    routed = {"model": "routed", "models": [], "cost_usd": None, "cost_complete": False, "usage": {}}
                usage = routed["usage"]
                row.update(
                    model=routed["model"],
                    models=routed["models"],
                    cost_usd=routed["cost_usd"],
                    cost_complete=routed["cost_complete"],
                    cost_source="call_ledger",
                    messages=1,
                    tokens_in=usage.get("input_tokens", 0),
                    tokens_out=usage.get("output_tokens", 0),
                    cache_read_tokens=usage.get("cache_read_tokens", 0),
                    cache_creation_tokens=usage.get("cache_creation_tokens", 0),
                    cache_recorded_messages=int(bool(usage.get("llm_calls"))),
                    llm_calls=usage.get("llm_calls", 0),
                    llm_timed_calls=usage.get("llm_timed_calls", 0),
                    llm_ttfb_calls=int(turn_timing_calls or 0) if turn_ttfb is not None else 0,
                    llm_duration_ms=usage.get("llm_duration_ms", 0),
                    timing_recorded_messages=int(bool(usage.get("llm_timed_calls"))),
                )
                row["llm_ttfb_ms"] = int(turn_ttfb or 0)
                existing = next(
                    (
                        r
                        for r in out
                        if r["session_id"] == row["session_id"]
                        and r["model"] == row["model"]
                        and r.get("cost_source") == "call_ledger"
                    ),
                    None,
                )
                if existing is None:
                    out.append(row)
                    continue
                for kind in (
                    "messages",
                    "tokens_in",
                    "tokens_out",
                    "cache_read_tokens",
                    "cache_creation_tokens",
                    "cache_recorded_messages",
                    "llm_calls",
                    "llm_timed_calls",
                    "llm_ttfb_calls",
                    "llm_duration_ms",
                    "llm_ttfb_ms",
                    "timing_recorded_messages",
                ):
                    existing[kind] += row[kind]
                if row["cost_usd"] is not None:
                    existing["cost_usd"] = (existing["cost_usd"] or 0.0) + row["cost_usd"]
                existing["cost_complete"] = existing["cost_complete"] and row["cost_complete"]
                existing["models"] = list(dict.fromkeys(existing["models"] + row["models"]))
        return out[:limit] if limit is not None else out

    def delete_message(self, session_id: str, message_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("SELECT 1 FROM chat_sessions WHERE id = :session_id FOR NO KEY UPDATE"),
                {"session_id": session_id},
            )
            deleted = conn.execute(
                sa.text("DELETE FROM chat_messages WHERE id = :id AND session_id = :session_id"),
                {"id": message_id, "session_id": session_id},
            ).rowcount
            if deleted:
                conn.execute(
                    sa.text(
                        "UPDATE chat_sessions SET "
                        "message_count = (SELECT COUNT(*) FROM chat_messages WHERE session_id = :session_id), "
                        "last_message_at = (SELECT MAX(created_at) FROM chat_messages WHERE session_id = :session_id) "
                        "WHERE id = :session_id"
                    ),
                    {"session_id": session_id},
                )

    def has_message(self, session_id: str, message_id: str, *, sender_email: str | None = None) -> bool:
        """Whether ``message_id`` is a message of ``session_id`` — the paged
        messages route's cursor check (see the DuckDB sibling
        ``ChatRepository.has_message``). ``sender_email`` narrows it to a
        message that person sent."""
        if not session_id or not message_id:
            return False
        sql = "SELECT 1 FROM chat_messages WHERE id = :id AND session_id = :session_id"
        params = {"id": message_id, "session_id": session_id}
        if sender_email is not None:
            sql += " AND lower(sender_email) = lower(:sender)"
            params["sender"] = sender_email
        with self._engine.connect() as conn:
            row = conn.execute(sa.text(sql + " LIMIT 1"), params).first()
        return row is not None

    def has_turn(self, session_id: str, turn_id: str) -> bool:
        """Whether ``turn_id`` is a turn of ``session_id`` -- i.e. at least
        one of the session's own messages carries it. The feedback endpoint
        asks this before keying a thumbs row on a caller-supplied turn id,
        so a participant of one session cannot attach feedback to a turn
        that belongs to another (design 2026-09-08 §3.5; review finding).
        """
        if not session_id or not turn_id:
            return False
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT 1 FROM chat_messages WHERE session_id = :session_id AND turn_id = :turn_id LIMIT 1"),
                {"session_id": session_id, "turn_id": turn_id},
            ).first()
        return row is not None

    def latest_turn_id(
        self,
        session_id: str,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
        among: list[str] | None = None,
    ) -> str | None:
        """The newest ``turn_id`` among ``session_id``'s messages written in
        ``[since, until]`` (either bound optional), restricted to ``among``
        when given (an empty ``among`` matches nothing). One indexed query —
        the external-outcome endpoint's lookup, which must resolve a run's
        last turn however many later messages the session has since grown.
        """
        if not session_id or (among is not None and not among):
            return None
        clauses = ["session_id = :session_id", "turn_id IS NOT NULL"]
        params: dict[str, object] = {"session_id": session_id}
        if since is not None:
            clauses.append("created_at >= :since")
            params["since"] = since
        if until is not None:
            clauses.append("created_at <= :until")
            params["until"] = until
        stmt_text = f"SELECT turn_id FROM chat_messages WHERE {' AND '.join(clauses)}"
        if among is not None:
            stmt_text += " AND turn_id IN :among"
            params["among"] = list(among)
        stmt = sa.text(stmt_text + " ORDER BY created_at DESC, id DESC LIMIT 1")
        if among is not None:
            stmt = stmt.bindparams(sa.bindparam("among", expanding=True))
        with self._engine.connect() as conn:
            row = conn.execute(stmt, params).first()
        return str(row[0]) if row is not None else None

    def assistant_message_for_turn(self, session_id: str, turn_id: str) -> ChatMessage | None:
        """The assistant message of ``turn_id`` in ``session_id`` — the row the
        next-actions accept endpoint verifies a chip text against and the
        mining job reads a turn's ``sources`` from. Newest wins if a turn ever
        carries two assistant rows (a partial save followed by the real one)."""
        if not session_id or not turn_id:
            return None
        with self._engine.connect() as conn:
            r = (
                conn.execute(
                    sa.text(
                        "SELECT id, session_id, role, content, tool_calls, parts, tokens_in, tokens_out, "
                        "cache_read_tokens, cache_creation_tokens, llm_calls, llm_duration_ms, llm_ttfb_ms, "
                        "model, sender_email, turn_id, client_msg_id, sender_agent_id, sender_session_id, created_at FROM chat_messages "
                        "WHERE session_id = :session_id AND turn_id = :turn_id AND role = 'assistant' "
                        "ORDER BY created_at DESC, id DESC LIMIT 1"
                    ),
                    {"session_id": session_id, "turn_id": turn_id},
                )
                .mappings()
                .first()
            )
        if r is None:
            return None
        return ChatMessage(
            id=r["id"],
            session_id=r["session_id"],
            role=r["role"],
            content=r["content"],
            tool_calls=_decode_json_column(r["tool_calls"]),
            parts=_decode_json_column(r["parts"]),
            tokens_in=r["tokens_in"],
            tokens_out=r["tokens_out"],
            cache_read_tokens=r["cache_read_tokens"],
            cache_creation_tokens=r["cache_creation_tokens"],
            llm_calls=r["llm_calls"],
            llm_duration_ms=r["llm_duration_ms"],
            llm_ttfb_ms=r["llm_ttfb_ms"],
            model=r["model"],
            sender_email=r["sender_email"],
            turn_id=r["turn_id"],
            client_msg_id=r["client_msg_id"],
            sender_agent_id=r["sender_agent_id"],
            sender_session_id=r["sender_session_id"],
            created_at=r["created_at"],
        )

    def assistant_contents_since(self, since: datetime | None, *, limit: int, surface: str | None = None) -> list[str]:
        """``content`` of assistant messages created since ``since`` (all when
        None), newest first, at most ``limit`` — what the next-actions telemetry
        read parses "offered" chips out of. ``surface`` narrows to sessions of
        one surface (``"web"`` for the chips a reader could actually click —
        a Slack or API answer carries the trailer too, but nobody can accept
        it there). Content only: the caller wants the fenced trailer, not the
        rows."""
        # ILIKE: the extractor (and the browser) match the fence name
        # case-insensitively, so the prefilter must too.
        clauses = ["m.role = 'assistant'", "m.content ILIKE :needle"]
        params: dict = {"needle": "%```next_actions%", "limit": limit}
        if since is not None:
            clauses.append("m.created_at >= :since")
            params["since"] = since
        if surface is not None:
            clauses.append("s.surface = :surface")
            params["surface"] = surface
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT m.content FROM chat_messages m JOIN chat_sessions s ON s.id = m.session_id WHERE "
                    + " AND ".join(clauses)
                    + " ORDER BY m.created_at DESC, m.id DESC LIMIT :limit"
                ),
                params,
            ).fetchall()
        return [r[0] or "" for r in rows]

    def latest_message_heads(self, session_ids: list[str], *, chars: int = 600) -> dict[str, str]:
        if not session_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT ids.sid, LEFT(m.content, :chars) "
                    "FROM unnest(CAST(:session_ids AS text[])) AS ids(sid) "
                    "JOIN LATERAL (SELECT content FROM chat_messages "
                    "WHERE session_id = ids.sid AND role IN ('user', 'assistant') "
                    "AND content IS NOT NULL AND TRIM(content) <> '' "
                    "ORDER BY created_at DESC, id DESC LIMIT 1) m ON TRUE"
                ),
                {"session_ids": list(session_ids), "chars": int(chars)},
            ).all()
        return {r[0]: r[1] or "" for r in rows}

    def conversation_heads(self, session_ids: list[str], *, chars: int = 600) -> dict[str, ConversationHead]:
        if not session_ids:
            return {}
        spoken = "role IN ('user', 'assistant') AND content IS NOT NULL AND TRIM(content) <> ''"
        asked = "role = 'user' AND content IS NOT NULL AND TRIM(content) <> ''"
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT ids.sid, LEFT(f.content, :chars), q.n, l.role "
                    "FROM unnest(CAST(:session_ids AS text[])) AS ids(sid) "
                    "JOIN LATERAL (SELECT role FROM chat_messages WHERE session_id = ids.sid AND "
                    + spoken
                    + " ORDER BY created_at DESC, id DESC LIMIT 1) l ON TRUE "
                    "LEFT JOIN LATERAL (SELECT content FROM chat_messages WHERE session_id = ids.sid AND "
                    + asked
                    + " ORDER BY created_at, id LIMIT 1) f ON TRUE "
                    "LEFT JOIN LATERAL (SELECT COUNT(*) AS n FROM (SELECT 1 FROM chat_messages "
                    "WHERE session_id = ids.sid AND " + asked + " LIMIT 2) two) q ON TRUE"
                ),
                {"session_ids": list(dict.fromkeys(session_ids)), "chars": int(chars)},
            ).all()
        return {
            r[0]: ConversationHead(first_question=r[1] or "", questions=int(r[2] or 0), last_speaker=r[3]) for r in rows
        }

    def list_for_sessions(self, session_ids: list[str]) -> dict[str, list[ChatMessage]]:
        """Every message for ``session_ids``, grouped by session and ordered
        oldest-first within each -- the conversation-corpus export's bulk
        read (design 2026-09-08 §3.12): one query for a whole page of
        sessions rather than one ``list_messages`` call per session.

        A session with no messages is not a key in the returned dict --
        callers that need every requested id present regardless use
        ``dict.get(session_id, [])``.
        """
        if not session_ids:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT id, session_id, role, content, tool_calls, parts, tokens_in, "
                        "tokens_out, cache_read_tokens, cache_creation_tokens, "
                        "model, sender_email, turn_id, client_msg_id, sender_agent_id, sender_session_id, "
                        "copied_from_message_id, created_at FROM chat_messages "
                        "WHERE session_id = ANY(:session_ids) ORDER BY session_id ASC, created_at ASC"
                    ),
                    {"session_ids": list(session_ids)},
                )
                .mappings()
                .all()
            )
        out: dict[str, list[ChatMessage]] = {}
        for r in rows:
            out.setdefault(r["session_id"], []).append(
                ChatMessage(
                    id=r["id"],
                    session_id=r["session_id"],
                    role=r["role"],
                    content=r["content"],
                    tool_calls=_decode_json_column(r["tool_calls"]),
                    parts=_decode_json_column(r["parts"]),
                    tokens_in=r["tokens_in"],
                    tokens_out=r["tokens_out"],
                    cache_read_tokens=r["cache_read_tokens"],
                    cache_creation_tokens=r["cache_creation_tokens"],
                    model=r["model"],
                    sender_email=r["sender_email"],
                    turn_id=r["turn_id"],
                    client_msg_id=r["client_msg_id"],
                    sender_agent_id=r["sender_agent_id"],
                    sender_session_id=r["sender_session_id"],
                    copied_from_message_id=r["copied_from_message_id"],
                    created_at=r["created_at"],
                )
            )
        return out
