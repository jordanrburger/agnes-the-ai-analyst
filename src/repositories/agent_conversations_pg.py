from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from app.chat.types import ChatMessage, ChatSession, Surface
from src.repositories.chat_messages_pg import _decode_json_column, insert_message_on
from src.repositories.chat_sessions_pg import _row_to_session

MAIN_THREAD = "main"
POST_KEY_PREFIX = "personal_agent"
UNSEEN_POSTS_LIMIT = 10

_MESSAGE_COLUMNS = (
    "id, session_id, role, content, tool_calls, parts, tokens_in, tokens_out, "
    "cache_read_tokens, cache_creation_tokens, llm_calls, llm_duration_ms, llm_ttfb_ms, "
    "model, sender_email, turn_id, client_msg_id, created_at"
)


@dataclass(frozen=True)
class AgentPost:
    message: ChatMessage
    created: bool
    seq: int


def _to_message(r) -> ChatMessage:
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
        created_at=r["created_at"],
    )


class AgentConversationPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get_main(self, user_email: str, agent_id: str) -> ChatSession | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM chat_sessions "
                        "WHERE user_email = :user_email AND agent_id = :agent_id AND agent_thread = 'main'"
                    ),
                    {"user_email": user_email, "agent_id": agent_id},
                )
                .mappings()
                .first()
            )
        return _row_to_session(row) if row else None

    def list_main_for_user(self, user_email: str) -> list[tuple[ChatSession, bool]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM chat_sessions WHERE user_email = :user_email AND agent_thread = 'main' "
                        "ORDER BY COALESCE(last_message_at, started_at) DESC, id DESC"
                    ),
                    {"user_email": user_email},
                )
                .mappings()
                .all()
            )
        sessions = [_row_to_session(r) for r in rows]
        return [(session, session.thread_agent_post_seq > session.thread_read_seq) for session in sessions]

    def ensure_main(
        self,
        *,
        user_email: str,
        agent_id: str,
        session_id: str | None = None,
        surface: Surface = Surface.WEB,
    ) -> tuple[ChatSession, bool]:
        new_id = session_id or f"chat_{secrets.token_hex(6)}"
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            inserted = conn.execute(
                sa.text(
                    "INSERT INTO chat_sessions "
                    "(id, user_email, surface, started_at, message_count, archived, agent_id, "
                    "delegation_depth, agent_thread, thread_segment_started_at) "
                    "VALUES (:id, :user_email, :surface, :now, 0, FALSE, :agent_id, 0, 'main', :now) "
                    "ON CONFLICT (user_email, agent_id) WHERE agent_thread = 'main' DO NOTHING "
                    "RETURNING id"
                ),
                {
                    "id": new_id,
                    "user_email": user_email,
                    "surface": surface.value,
                    "now": now,
                    "agent_id": agent_id,
                },
            ).first()
        main = self.get_main(user_email, agent_id)
        assert main is not None
        return main, inserted is not None

    def start_segment(self, session_id: str, token_base: int) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE chat_sessions SET thread_segment_started_at = :now, "
                    "thread_segment_token_base = :base "
                    "WHERE id = :id AND agent_thread = 'main'"
                ),
                {"now": datetime.now(UTC), "base": int(token_base), "id": session_id},
            )

    def mark_segment_due(self, session_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE chat_sessions SET thread_segment_started_at = NULL WHERE id = :id AND agent_thread = 'main'"
                ),
                {"id": session_id},
            )

    def mark_read(self, session_id: str, seq: int) -> int:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "UPDATE chat_sessions SET thread_read_seq = "
                    "GREATEST(thread_read_seq, LEAST(:seq, thread_agent_post_seq)) "
                    "WHERE id = :id AND agent_thread = 'main' RETURNING thread_read_seq"
                ),
                {"seq": max(int(seq), 0), "id": session_id},
            ).first()
        return int(row[0]) if row else 0

    def advance_agent_post_seq(self, conn: Connection, session_id: str) -> int:
        row = conn.execute(
            sa.text(
                "UPDATE chat_sessions SET thread_agent_post_seq = thread_agent_post_seq + 1 "
                "WHERE id = :id AND agent_thread = 'main' RETURNING thread_agent_post_seq"
            ),
            {"id": session_id},
        ).first()
        if row is None:
            raise LookupError(f"not a main conversation: {session_id}")
        return int(row[0])

    def append_agent_post(
        self,
        conn: Connection,
        *,
        session_id: str,
        content: str,
        client_msg_id: str,
        parts: list[dict] | None = None,
        model: str | None = None,
        turn_id: str | None = None,
    ) -> AgentPost:
        locked = conn.execute(
            sa.text(
                "SELECT thread_agent_post_seq FROM chat_sessions WHERE id = :id AND agent_thread = 'main' FOR UPDATE"
            ),
            {"id": session_id},
        ).first()
        if locked is None:
            raise LookupError(f"not a main conversation: {session_id}")
        existing = (
            conn.execute(
                sa.text(
                    f"SELECT {_MESSAGE_COLUMNS} FROM chat_messages WHERE session_id = :id AND client_msg_id = :cid"
                ),
                {"id": session_id, "cid": client_msg_id},
            )
            .mappings()
            .first()
        )
        if existing is not None:
            return AgentPost(message=_to_message(existing), created=False, seq=int(locked[0]))
        msg_id = f"msg_{secrets.token_hex(6)}"
        now = datetime.now(UTC)
        insert_message_on(
            conn,
            msg_id=msg_id,
            now=now,
            session_id=session_id,
            role="assistant",
            content=content,
            tool_calls=None,
            parts=parts,
            tokens_in=None,
            tokens_out=None,
            cache_read_tokens=None,
            cache_creation_tokens=None,
            llm_calls=None,
            llm_duration_ms=None,
            llm_ttfb_ms=None,
            model=model,
            sender_email=None,
            turn_id=turn_id,
            client_msg_id=client_msg_id,
        )
        seq = self.advance_agent_post_seq(conn, session_id)
        message = ChatMessage(
            id=msg_id,
            session_id=session_id,
            role="assistant",
            content=content,
            tool_calls=None,
            parts=parts,
            tokens_in=None,
            tokens_out=None,
            cache_read_tokens=None,
            cache_creation_tokens=None,
            llm_calls=None,
            llm_duration_ms=None,
            llm_ttfb_ms=None,
            model=model,
            sender_email=None,
            turn_id=turn_id,
            client_msg_id=client_msg_id,
            created_at=now,
        )
        return AgentPost(message=message, created=True, seq=seq)

    def unseen_agent_posts(self, session_id: str, limit: int = UNSEEN_POSTS_LIMIT) -> list[ChatMessage]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_MESSAGE_COLUMNS} FROM chat_messages m WHERE m.session_id = :id "
                        "AND starts_with(m.client_msg_id, :prefix) AND (m.created_at, m.id) > ("
                        "SELECT COALESCE(thread_posts_consumed_at, '-infinity'::timestamptz), "
                        "COALESCE(thread_posts_consumed_id, '') FROM chat_sessions WHERE id = :id) "
                        "ORDER BY m.created_at ASC, m.id ASC LIMIT :limit"
                    ),
                    {"id": session_id, "prefix": POST_KEY_PREFIX, "limit": int(limit)},
                )
                .mappings()
                .all()
            )
        return [_to_message(r) for r in rows]

    def consume_agent_posts(self, session_id: str, upto_at: datetime, upto_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE chat_sessions SET thread_posts_consumed_at = :at, thread_posts_consumed_id = :mid "
                    "WHERE id = :id AND agent_thread = 'main' AND "
                    "(:at, :mid) > (COALESCE(thread_posts_consumed_at, '-infinity'::timestamptz), "
                    "COALESCE(thread_posts_consumed_id, ''))"
                ),
                {"id": session_id, "at": upto_at, "mid": upto_id},
            )

    def note_away_reply(self, session_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE chat_sessions SET thread_agent_post_seq = thread_agent_post_seq + 1 "
                    "WHERE id = :id AND agent_thread = 'main'"
                ),
                {"id": session_id},
            )

    def list_messages_before(
        self, session_id: str, *, before_id: str | None = None, limit: int = 50
    ) -> tuple[list[ChatMessage], bool]:
        params: dict = {"session_id": session_id, "limit": int(limit) + 1}
        with self._engine.connect() as conn:
            clause = ""
            if before_id:
                anchor = conn.execute(
                    sa.text("SELECT created_at FROM chat_messages WHERE id = :id AND session_id = :session_id"),
                    {"id": before_id, "session_id": session_id},
                ).scalar()
                if anchor is None:
                    raise LookupError(before_id)
                clause = " AND (created_at < :anchor OR (created_at = :anchor AND id < :anchor_id))"
                params["anchor"] = anchor
                params["anchor_id"] = before_id
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_MESSAGE_COLUMNS} FROM chat_messages WHERE session_id = :session_id"
                        + clause
                        + " ORDER BY created_at DESC, id DESC LIMIT :limit"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        has_more = len(rows) > limit
        page = [_to_message(r) for r in rows[:limit]]
        page.reverse()
        return page, has_more
