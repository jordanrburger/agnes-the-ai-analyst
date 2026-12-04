from __future__ import annotations

import json
import secrets
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from app.chat.types import ChatMessage, ChatSession, Surface
from src.repositories.chat_messages_pg import _decode_json_column, _gen_id, insert_message_on
from src.repositories.chat_sessions_pg import _row_to_session
from src.brain_testing.context import stamp_value

MAIN_THREAD = "main"
TOPIC_THREAD = "topic"
POST_KEY_PREFIX = "personal_agent"
AGENT_POST_KEY_PREFIX = "agent_post:"
POST_KEY_PREFIXES = (POST_KEY_PREFIX, AGENT_POST_KEY_PREFIX)
OPENING_KEY_PREFIXES = ("agent-greeting-", "agent-setup-")
UNSEEN_POSTS_LIMIT = 10
TITLE_MAX_CHARS = 120

_MESSAGE_COLUMNS = (
    "id, session_id, role, content, tool_calls, parts, tokens_in, tokens_out, "
    "cache_read_tokens, cache_creation_tokens, llm_calls, llm_duration_ms, llm_ttfb_ms, "
    "model, sender_email, turn_id, client_msg_id, sender_agent_id, sender_session_id, created_at"
)


_HOME_PIN = (
    "(SELECT CAST(:now AS TIMESTAMPTZ) WHERE EXISTS (SELECT 1 FROM personal_agents p "
    "JOIN agents a ON a.id = p.agent_id WHERE p.agent_id = CAST(:agent_id AS VARCHAR) "
    "AND a.is_default AND a.deleted_at IS NULL))"
)


@dataclass(frozen=True)
class AgentPost:
    message: ChatMessage
    created: bool
    seq: int


@dataclass(frozen=True)
class MainSummary:
    last_role: str | None
    last_text: str | None
    last_inbound_at: datetime | None


@dataclass(frozen=True)
class ThreadPostResult:
    session_id: str
    message_id: str
    seq: int
    replayed: bool
    topic_created: bool
    thread: ChatSession
    title: str | None = None


class TopicLimitReached(Exception):
    def __init__(self, limit: int) -> None:
        super().__init__(f"open topic limit reached: {limit}")
        self.limit = limit


class TopicClosed(Exception):
    pass


class ScheduledResultNotEligible(Exception):
    pass


class ScheduledResultPaused(Exception):
    pass


class TopicHasTask(Exception):
    pass


class TopicNotFound(LookupError):
    pass


class TurnRunning(Exception):
    pass


class OperationKeyConflict(Exception):
    pass


class PostRateLimited(Exception):
    def __init__(self, limit: int) -> None:
        super().__init__(f"post limit reached: {limit}")
        self.limit = limit


class OwnThread(Exception):
    pass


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
        sender_agent_id=r["sender_agent_id"],
        sender_session_id=r["sender_session_id"],
        created_at=r["created_at"],
    )


class AgentConversationPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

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
                    "delegation_depth, agent_thread, thread_segment_started_at, pinned_at, test_run_id) "
                    f"VALUES (:id, :user_email, :surface, :now, 0, FALSE, :agent_id, 0, 'main', :now, {_HOME_PIN}, "
                    ":test_run_id) "
                    "ON CONFLICT (user_email, agent_id) WHERE agent_thread = 'main' DO NOTHING "
                    "RETURNING id"
                ),
                {
                    "id": new_id,
                    "user_email": user_email,
                    "surface": surface.value,
                    "now": now,
                    "agent_id": agent_id,
                    "test_run_id": stamp_value(),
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
                    "WHERE id = :id AND agent_thread IS NOT NULL"
                ),
                {"now": datetime.now(UTC), "base": int(token_base), "id": session_id},
            )

    def start_profile_segment(self, session_id: str, profile: str, token_base: int) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE chat_sessions SET thread_segment_token_base = :base "
                    "WHERE id = :id AND profile = :profile AND agent_thread IS NULL"
                ),
                {"base": int(token_base), "id": session_id, "profile": profile},
            )

    def mark_segment_due(self, session_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE chat_sessions SET thread_segment_started_at = NULL WHERE id = :id AND agent_thread IS NOT NULL"
                ),
                {"id": session_id},
            )

    def mark_read(self, session_id: str, seq: int) -> int:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "UPDATE chat_sessions SET thread_read_seq = "
                    "GREATEST(thread_read_seq, LEAST(:seq, thread_agent_post_seq)) "
                    "WHERE id = :id AND agent_thread IS NOT NULL RETURNING thread_read_seq"
                ),
                {"seq": max(int(seq), 0), "id": session_id},
            ).first()
        return int(row[0]) if row else 0

    def mark_unread(self, session_id: str) -> int:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "UPDATE chat_sessions SET thread_read_seq = "
                    "LEAST(thread_read_seq, thread_agent_post_seq - 1) "
                    "WHERE id = :id AND agent_thread IS NOT NULL RETURNING thread_read_seq"
                ),
                {"id": session_id},
            ).first()
        return int(row[0]) if row else 0

    def main_summaries_for_user(self, user_email: str) -> dict[str, MainSummary]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT s.id, latest.role, latest.content, inbound.created_at AS inbound_at "
                        "FROM chat_sessions s "
                        "LEFT JOIN LATERAL (SELECT m.role, m.content FROM chat_messages m "
                        "WHERE m.session_id = s.id AND m.role IN ('user', 'assistant') "
                        "AND btrim(COALESCE(m.content, '')) <> '' "
                        "ORDER BY m.created_at DESC, m.id DESC LIMIT 1) latest ON true "
                        "LEFT JOIN LATERAL (SELECT m.created_at FROM chat_messages m "
                        "WHERE m.session_id = s.id AND (m.role = 'user' "
                        "OR starts_with(m.client_msg_id, :prefix_main) "
                        "OR starts_with(m.client_msg_id, :prefix_topic) "
                        "OR starts_with(m.client_msg_id, :prefix_greeting) "
                        "OR starts_with(m.client_msg_id, :prefix_setup)) "
                        "ORDER BY m.created_at DESC, m.id DESC LIMIT 1) inbound ON true "
                        "WHERE s.user_email = :user_email AND s.agent_thread = 'main'"
                    ),
                    {
                        "user_email": user_email,
                        "prefix_main": POST_KEY_PREFIXES[0],
                        "prefix_topic": POST_KEY_PREFIXES[1],
                        "prefix_greeting": OPENING_KEY_PREFIXES[0],
                        "prefix_setup": OPENING_KEY_PREFIXES[1],
                    },
                )
                .mappings()
                .all()
            )
        return {
            r["id"]: MainSummary(
                last_role=r["role"],
                last_text=r["content"],
                last_inbound_at=r["inbound_at"],
            )
            for r in rows
        }

    def advance_agent_post_seq(self, conn: Connection, session_id: str) -> int:
        row = conn.execute(
            sa.text(
                "UPDATE chat_sessions SET thread_agent_post_seq = thread_agent_post_seq + 1 "
                "WHERE id = :id AND agent_thread IS NOT NULL RETURNING thread_agent_post_seq"
            ),
            {"id": session_id},
        ).first()
        if row is None:
            raise LookupError(f"not an agent thread: {session_id}")
        return int(row[0])

    def append_opening(self, *, session_id: str, content: str, client_msg_id: str) -> None:
        try:
            with self._engine.begin() as conn:
                insert_message_on(
                    conn,
                    msg_id=f"msg_{secrets.token_hex(6)}",
                    now=datetime.now(UTC),
                    session_id=session_id,
                    role="assistant",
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
                    sender_email=None,
                    turn_id=None,
                    client_msg_id=client_msg_id,
                )
                self.advance_agent_post_seq(conn, session_id)
        except sa.exc.IntegrityError as exc:
            if "uq_chat_messages_session_client_msg_id" not in str(exc.orig):
                raise

    def ensure_main_on(self, conn: Connection, *, session_id: str, user_email: str, agent_id: str) -> ChatSession:
        return self._ensure_main_on(conn, session_id, user_email, agent_id)

    def lock_thread_on(self, conn: Connection, session_id: str) -> bool:
        return self._fetch_session(conn, session_id, lock=True) is not None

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
                "SELECT thread_agent_post_seq, thread_closed_at FROM chat_sessions "
                "WHERE id = :id AND agent_thread IS NOT NULL FOR UPDATE"
            ),
            {"id": session_id},
        ).first()
        if locked is None:
            raise LookupError(f"not an agent thread: {session_id}")
        if locked[1] is not None:
            raise TopicClosed(session_id)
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
        now = conn.execute(sa.text("SELECT clock_timestamp()")).scalar()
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
                        f"SELECT {_MESSAGE_COLUMNS} FROM chat_messages m WHERE m.session_id = :id AND m.role = 'assistant' "
                        "AND (starts_with(m.client_msg_id, :prefix_main) OR starts_with(m.client_msg_id, :prefix_topic)) "
                        "AND (m.created_at, m.id) > ("
                        "SELECT COALESCE(thread_posts_consumed_at, '-infinity'::timestamptz), "
                        "COALESCE(thread_posts_consumed_id, '') FROM chat_sessions WHERE id = :id) "
                        "ORDER BY m.created_at ASC, m.id ASC LIMIT :limit"
                    ),
                    {
                        "id": session_id,
                        "prefix_main": POST_KEY_PREFIXES[0],
                        "prefix_topic": POST_KEY_PREFIXES[1],
                        "limit": int(limit),
                    },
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
                    "WHERE id = :id AND agent_thread IS NOT NULL AND "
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
                    "WHERE id = :id AND agent_thread IS NOT NULL"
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

    @staticmethod
    def _lock_pair(conn: Connection, user_email: str, agent_id: str) -> None:
        conn.execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"agent_threads:{user_email}|{agent_id}"},
        )

    @staticmethod
    def _fetch_session(conn: Connection, session_id: str, *, lock: bool = False) -> ChatSession | None:
        row = (
            conn.execute(
                sa.text(
                    "SELECT * FROM chat_sessions WHERE id = :id AND agent_thread IS NOT NULL"
                    + (" FOR UPDATE" if lock else "")
                ),
                {"id": session_id},
            )
            .mappings()
            .first()
        )
        return _row_to_session(row) if row else None

    def get_thread(self, session_id: str) -> ChatSession | None:
        with self._engine.connect() as conn:
            return self._fetch_session(conn, session_id)

    def get_topic(self, user_email: str, agent_id: str, topic_id: str) -> ChatSession | None:
        thread = self.get_thread(topic_id)
        if (
            thread is None
            or thread.agent_thread != TOPIC_THREAD
            or thread.user_email != user_email
            or thread.agent_id != agent_id
        ):
            return None
        return thread

    @staticmethod
    def _count_open_topics(conn: Connection, user_email: str, agent_id: str, *, exclude: str | None = None) -> int:
        return int(
            conn.execute(
                sa.text(
                    "SELECT COUNT(*) FROM chat_sessions WHERE user_email = :user_email AND agent_id = :agent_id "
                    "AND agent_thread = 'topic' AND thread_closed_at IS NULL AND id IS DISTINCT FROM :exclude"
                ),
                {"user_email": user_email, "agent_id": agent_id, "exclude": exclude},
            ).scalar()
            or 0
        )

    @staticmethod
    def _ensure_main_on(conn: Connection, session_id: str, user_email: str, agent_id: str) -> ChatSession:
        conn.execute(
            sa.text(
                "INSERT INTO chat_sessions "
                "(id, user_email, surface, started_at, message_count, archived, agent_id, "
                "delegation_depth, agent_thread, thread_segment_started_at, pinned_at, test_run_id) "
                f"VALUES (:id, :user_email, :surface, :now, 0, FALSE, :agent_id, 0, 'main', :now, {_HOME_PIN}, "
                ":test_run_id) "
                "ON CONFLICT (user_email, agent_id) WHERE agent_thread = 'main' DO NOTHING"
            ),
            {
                "id": session_id,
                "user_email": user_email,
                "surface": Surface.WEB.value,
                "now": datetime.now(UTC),
                "agent_id": agent_id,
                "test_run_id": stamp_value(),
            },
        )
        row = (
            conn.execute(
                sa.text(
                    "SELECT * FROM chat_sessions WHERE user_email = :user_email AND agent_id = :agent_id "
                    "AND agent_thread = 'main'"
                ),
                {"user_email": user_email, "agent_id": agent_id},
            )
            .mappings()
            .one()
        )
        return _row_to_session(row)

    def _create_topic_on(
        self,
        conn: Connection,
        *,
        session_id: str,
        main_session_id: str,
        user_email: str,
        agent_id: str,
        title: str | None,
        created_by: str,
        limit: int,
    ) -> ChatSession:
        if self._count_open_topics(conn, user_email, agent_id) >= limit:
            raise TopicLimitReached(limit)
        self._ensure_main_on(conn, main_session_id, user_email, agent_id)
        now = datetime.now(UTC)
        conn.execute(
            sa.text(
                "INSERT INTO chat_sessions "
                "(id, user_email, surface, started_at, message_count, archived, agent_id, delegation_depth, "
                "agent_thread, thread_segment_started_at, title, thread_created_by, test_run_id) "
                "VALUES (:id, :user_email, :surface, :now, 0, FALSE, :agent_id, 0, 'topic', :now, :title, :created_by, "
                ":test_run_id)"
            ),
            {
                "id": session_id,
                "user_email": user_email,
                "surface": Surface.WEB.value,
                "now": now,
                "agent_id": agent_id,
                "title": title[:TITLE_MAX_CHARS] if title else None,
                "created_by": created_by,
                "test_run_id": stamp_value(),
            },
        )
        topic = self._fetch_session(conn, session_id)
        assert topic is not None
        return topic

    def create_topic(
        self,
        *,
        session_id: str,
        main_session_id: str,
        user_email: str,
        agent_id: str,
        title: str | None,
        created_by: str,
        limit: int,
    ) -> ChatSession:
        with self._engine.begin() as conn:
            self._lock_pair(conn, user_email, agent_id)
            return self._create_topic_on(
                conn,
                session_id=session_id,
                main_session_id=main_session_id,
                user_email=user_email,
                agent_id=agent_id,
                title=title,
                created_by=created_by,
                limit=limit,
            )

    def continue_topic(
        self,
        *,
        session_id: str,
        main_session_id: str,
        user_email: str,
        agent_id: str,
        title: str | None,
        limit: int,
        messages: list[ChatMessage],
        marker_parts: list[dict],
        source_session_id: str,
    ) -> tuple[ChatSession, int]:
        turns: dict[str, str] = {}
        with self._engine.begin() as conn:
            self._lock_pair(conn, user_email, agent_id)
            self._create_topic_on(
                conn,
                session_id=session_id,
                main_session_id=main_session_id,
                user_email=user_email,
                agent_id=agent_id,
                title=title,
                created_by="person",
                limit=limit,
            )
            conn.execute(
                sa.text(
                    "UPDATE chat_sessions t SET private_since = s.private_since, "
                    "knowledge_repository_touched_at = s.knowledge_repository_touched_at "
                    "FROM chat_sessions s WHERE t.id = :id AND s.id = :source"
                ),
                {"id": session_id, "source": source_session_id},
            )
            for message in messages:
                turn_id = None
                if message.turn_id:
                    turn_id = turns.setdefault(message.turn_id, str(uuid.uuid4()))
                insert_message_on(
                    conn,
                    msg_id=_gen_id("msg"),
                    now=message.created_at,
                    session_id=session_id,
                    role=message.role,
                    content=message.content,
                    tool_calls=message.tool_calls,
                    parts=message.parts,
                    tokens_in=None,
                    tokens_out=None,
                    cache_read_tokens=None,
                    cache_creation_tokens=None,
                    llm_calls=None,
                    llm_duration_ms=None,
                    llm_ttfb_ms=None,
                    model=message.model,
                    sender_email=message.sender_email,
                    turn_id=turn_id,
                    client_msg_id=None,
                    sender_agent_id=message.sender_agent_id,
                    sender_session_id=message.sender_session_id,
                    copied_from_message_id=message.id,
                )
            now = datetime.now(UTC)
            insert_message_on(
                conn,
                msg_id=_gen_id("msg"),
                now=now,
                session_id=session_id,
                role="system",
                content="",
                tool_calls=None,
                parts=marker_parts,
                tokens_in=None,
                tokens_out=None,
                cache_read_tokens=None,
                cache_creation_tokens=None,
                llm_calls=None,
                llm_duration_ms=None,
                llm_ttfb_ms=None,
                model=None,
                sender_email=user_email,
                turn_id=None,
                client_msg_id=None,
            )
            topic = self._fetch_session(conn, session_id)
        assert topic is not None
        return topic, len(messages)

    def topic_has_task(self, session_id: str) -> bool:
        with self._engine.connect() as conn:
            return bool(
                conn.execute(
                    sa.text("SELECT 1 FROM agent_tasks WHERE topic_session_id = :id LIMIT 1"), {"id": session_id}
                ).first()
            )

    def delete_topic(self, session_id: str) -> bool:
        from src.repositories.chat_sessions_pg import scrub_deleted_session_on
        from src.repositories.copilot_background_runs_pg import lock_privacy_on

        with self._engine.begin() as conn:
            topic = self._fetch_session(conn, session_id)
            if topic is None or topic.agent_thread != TOPIC_THREAD or not topic.agent_id:
                return False
            self._lock_pair(conn, topic.user_email, topic.agent_id)
            lock_privacy_on(conn, exclusive=True)
            if conn.execute(
                sa.text("SELECT 1 FROM agent_tasks WHERE topic_session_id = :id LIMIT 1"), {"id": session_id}
            ).first():
                raise TopicHasTask()
            deleted = conn.execute(
                sa.text("DELETE FROM chat_sessions WHERE id = :id AND agent_thread = 'topic'"), {"id": session_id}
            ).rowcount
            if not deleted:
                return False
            scrub_deleted_session_on(conn, session_id)
            conn.execute(sa.text("DELETE FROM agent_thread_post_receipts WHERE session_id = :id"), {"id": session_id})
        return True

    def acquire_topic_on(
        self,
        conn: Connection,
        *,
        existing_topic_id: str | None,
        session_id: str,
        main_session_id: str,
        user_email: str,
        agent_id: str,
        title: str,
        limit: int,
    ) -> ChatSession:
        self._lock_pair(conn, user_email, agent_id)
        if existing_topic_id:
            topic = self._fetch_session(conn, existing_topic_id, lock=True)
            if (
                topic is not None
                and topic.agent_thread == TOPIC_THREAD
                and topic.user_email == user_email
                and topic.agent_id == agent_id
            ):
                if topic.thread_closed_at is None:
                    return topic
                if self._count_open_topics(conn, user_email, agent_id, exclude=topic.id) >= limit:
                    raise TopicLimitReached(limit)
                conn.execute(
                    sa.text("UPDATE chat_sessions SET thread_closed_at = NULL, archived = FALSE WHERE id = :id"),
                    {"id": topic.id},
                )
                reopened = self._fetch_session(conn, topic.id)
                assert reopened is not None
                return reopened
        return self._create_topic_on(
            conn,
            session_id=session_id,
            main_session_id=main_session_id,
            user_email=user_email,
            agent_id=agent_id,
            title=title,
            created_by="agent",
            limit=limit,
        )

    def rename_topic(self, session_id: str, title: str) -> ChatSession | None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE chat_sessions SET title = :title WHERE id = :id AND agent_thread = 'topic'"),
                {"title": title[:TITLE_MAX_CHARS], "id": session_id},
            )
            return self._fetch_session(conn, session_id)

    def update_topic(
        self,
        session_id: str,
        *,
        title: str | None = None,
        closed: bool | None = None,
        turn_in_flight: Callable[[], bool],
        limit: int,
    ) -> ChatSession:
        with self._engine.begin() as conn:
            probe = self._fetch_session(conn, session_id)
            if probe is None or probe.agent_thread != TOPIC_THREAD:
                raise TopicNotFound(session_id)
            if closed is False:
                self._lock_pair(conn, probe.user_email, probe.agent_id)
            topic = self._fetch_session(conn, session_id, lock=True)
            assert topic is not None
            if closed is True and topic.thread_closed_at is None:
                if turn_in_flight():
                    raise TurnRunning(session_id)
                closed_at = datetime.now(UTC)
                conn.execute(
                    sa.text("UPDATE chat_sessions SET thread_closed_at = :now WHERE id = :id"),
                    {"now": closed_at, "id": session_id},
                )
                from src.repositories.agent_tasks_pg import TASK_CANCELLER, cancel_open_for_topic_on

                cancel_open_for_topic_on(conn, session_id, by=TASK_CANCELLER, now=closed_at)
            elif closed is False and topic.thread_closed_at is not None:
                if self._count_open_topics(conn, topic.user_email, topic.agent_id, exclude=session_id) >= limit:
                    raise TopicLimitReached(limit)
                conn.execute(
                    sa.text("UPDATE chat_sessions SET thread_closed_at = NULL, archived = FALSE WHERE id = :id"),
                    {"id": session_id},
                )
            if title is not None:
                conn.execute(
                    sa.text("UPDATE chat_sessions SET title = :title WHERE id = :id"),
                    {"title": title[:TITLE_MAX_CHARS], "id": session_id},
                )
            updated = self._fetch_session(conn, session_id)
            assert updated is not None
            return updated

    def close_topic(self, session_id: str, *, turn_in_flight: Callable[[], bool]) -> ChatSession:
        return self.update_topic(session_id, closed=True, turn_in_flight=turn_in_flight, limit=0)

    def reopen_topic(self, session_id: str, *, limit: int) -> ChatSession:
        return self.update_topic(session_id, closed=False, turn_in_flight=lambda: False, limit=limit)

    def list_threads(
        self,
        user_email: str,
        agent_id: str,
        *,
        include_closed: bool,
        closed_only: bool = False,
        limit: int = 50,
        after: tuple[int, datetime, str] | None = None,
    ) -> list[ChatSession]:
        sql = (
            "SELECT * FROM chat_sessions WHERE user_email = :user_email AND agent_id = :agent_id "
            "AND agent_thread IS NOT NULL "
            "AND (CASE WHEN :closed_only THEN thread_closed_at IS NOT NULL "
            "WHEN :include_closed THEN TRUE ELSE thread_closed_at IS NULL END) "
        )
        params: dict = {
            "user_email": user_email,
            "agent_id": agent_id,
            "include_closed": include_closed,
            "closed_only": closed_only,
            "limit": int(limit),
        }
        if after is not None:
            sql += (
                "AND ((CASE WHEN agent_thread = 'main' THEN 1 ELSE 0 END), started_at, id) "
                "< (:a_rank, :a_started, :a_id) "
            )
            params["a_rank"], params["a_started"], params["a_id"] = after
        sql += (
            "ORDER BY (CASE WHEN agent_thread = 'main' THEN 1 ELSE 0 END) DESC, started_at DESC, id DESC LIMIT :limit"
        )
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), params).mappings().all()
        return [_row_to_session(r) for r in rows]

    def list_open_topics_for_user(self, user_email: str) -> list[ChatSession]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM chat_sessions WHERE user_email = :user_email AND agent_thread = 'topic' "
                        "AND thread_closed_at IS NULL "
                        "ORDER BY COALESCE(last_message_at, started_at) DESC, id DESC"
                    ),
                    {"user_email": user_email},
                )
                .mappings()
                .all()
            )
        return [_row_to_session(r) for r in rows]

    def post_scheduled_result_on(
        self,
        conn: Connection,
        *,
        run_id: str,
        content: str,
        fingerprint: str,
        new_session_id: str,
    ) -> ThreadPostResult:
        from src.repositories.agent_pauses_pg import is_paused_on, lock_agent_shared_on

        legacy = conn.execute(
            sa.text(
                "SELECT 1 FROM jobs WHERE kind='agent-schedule-result-post' AND idempotency_key=:key "
                "AND CAST(payload_json AS jsonb)=CAST(:payload AS jsonb)"
            ),
            {"key": "agent-schedule-result-post:" + run_id, "payload": json.dumps({"run_id": run_id})},
        ).first()
        if legacy is None:
            raise ScheduledResultNotEligible("scheduled_result_legacy_job_missing")
        agent_id = conn.execute(sa.text("SELECT agent_id FROM agent_runs WHERE id = :id"), {"id": run_id}).scalar()
        if not agent_id:
            raise ScheduledResultNotEligible("scheduled_result_run_missing")
        lock_agent_shared_on(conn, agent_id)
        if is_paused_on(conn, agent_id):
            raise ScheduledResultPaused("agent_paused")
        run = (
            conn.execute(
                sa.text(
                    "SELECT r.*, a.owner_user_id AS current_owner, a.deleted_at AS agent_deleted_at, "
                    "u.email AS owner_email, u.active AS owner_active FROM agent_runs r "
                    "JOIN agents a ON a.id = r.agent_id JOIN users u ON u.id = r.owner_user_id "
                    "WHERE r.id = :id FOR UPDATE OF r, a, u"
                ),
                {"id": run_id},
            )
            .mappings()
            .first()
        )
        if (
            run is None
            or run["status"] != "succeeded"
            or run["trigger_kind"] != "schedule"
            or run["current_owner"] != run["owner_user_id"]
            or run["agent_deleted_at"] is not None
            or not run["owner_active"]
            or run["cancel_requested_at"] is not None
            or run["triggered_by_user_id"] not in (None, run["owner_user_id"])
        ):
            raise ScheduledResultNotEligible("scheduled_result_run_not_eligible")
        bound = conn.execute(sa.text("SELECT 1 FROM agent_task_runs WHERE run_id = :id"), {"id": run_id}).first()
        source_row = (
            conn.execute(sa.text("SELECT * FROM chat_sessions WHERE id = :id FOR UPDATE"), {"id": run["session_id"]})
            .mappings()
            .first()
        )
        source = _row_to_session(source_row) if source_row is not None else None
        if (
            bound is not None
            or source is None
            or source.agent_id != agent_id
            or source.user_email.lower() != run["owner_email"].lower()
            or source.channel_thread_id is not None
        ):
            raise ScheduledResultNotEligible("scheduled_result_source_not_eligible")
        producer_id = f"run:{run_id}"
        operation_key = "schedule-result-v1"
        producer_key = f"{producer_id}:{operation_key}"
        self._lock_pair(conn, run["owner_email"], agent_id)
        receipt = self._post_receipt_on(conn, producer_key, fingerprint, operation_key)
        if receipt is not None:
            return receipt
        destination = self._ensure_main_on(conn, new_session_id, run["owner_email"], agent_id)
        if destination.id == source.id or destination.archived or destination.thread_closed_at is not None:
            raise ScheduledResultNotEligible("scheduled_result_destination_not_eligible")
        if source.private_since is not None or source.knowledge_repository_touched_at is not None:
            conn.execute(
                sa.text(
                    "UPDATE chat_sessions SET private_since = COALESCE(private_since, :private_since), "
                    "knowledge_repository_touched_at = COALESCE(knowledge_repository_touched_at, :repository_at) "
                    "WHERE id = :id"
                ),
                {
                    "id": destination.id,
                    "private_since": source.private_since or datetime.now(UTC),
                    "repository_at": source.knowledge_repository_touched_at,
                },
            )
        existing = (
            conn.execute(
                sa.text(
                    "SELECT m.id, m.parts, p.seq FROM agent_thread_post_receipts p "
                    "JOIN chat_messages m ON m.id = p.message_id AND m.session_id = p.session_id "
                    "WHERE p.producer_id = :producer AND p.session_id = :session AND m.role = 'assistant' "
                    "AND m.content = :content ORDER BY p.created_at, p.producer_key LIMIT 1 FOR UPDATE OF m"
                ),
                {"producer": producer_id, "session": destination.id, "content": content},
            )
            .mappings()
            .first()
        )
        marker = {"v": 1, "run_id": run_id}
        if existing is not None:
            stored_parts = _decode_json_column(existing["parts"])
            if stored_parts is not None and not isinstance(stored_parts, list):
                raise ScheduledResultNotEligible("scheduled_result_message_parts_invalid")
            parts = list(stored_parts or [])
            for index, part in enumerate(parts):
                if isinstance(part, dict) and part.get("type") == "text":
                    parts[index] = {**part, "scheduled_run_result": marker}
                    break
            else:
                parts.append({"type": "text", "text": content, "scheduled_run_result": marker})
            conn.execute(
                sa.text("UPDATE chat_messages SET parts = CAST(:parts AS JSONB) WHERE id = :id"),
                {"id": existing["id"], "parts": json.dumps(parts)},
            )
            message_id, seq = existing["id"], int(existing["seq"])
        else:
            post = self.append_agent_post(
                conn,
                session_id=destination.id,
                content=content,
                client_msg_id=f"{AGENT_POST_KEY_PREFIX}{producer_key}",
                parts=[{"type": "text", "text": content, "scheduled_run_result": marker}],
            )
            message_id, seq = post.message.id, post.seq
        thread = self._fetch_session(conn, destination.id)
        assert thread is not None
        result = ThreadPostResult(
            session_id=destination.id,
            message_id=message_id,
            seq=seq,
            replayed=False,
            topic_created=False,
            thread=thread,
            title=thread.title,
        )
        self._record_post_receipt_on(conn, producer_id, operation_key, fingerprint, result)
        return result

    def _post_receipt_on(
        self, conn: Connection, producer_key: str, fingerprint: str, operation_key: str
    ) -> ThreadPostResult | None:
        receipt = (
            conn.execute(
                sa.text("SELECT fingerprint, response FROM agent_thread_post_receipts WHERE producer_key = :key"),
                {"key": producer_key},
            )
            .mappings()
            .first()
        )
        if receipt is None:
            return None
        if receipt["fingerprint"] != fingerprint:
            raise OperationKeyConflict(operation_key)
        stored = json.loads(receipt["response"])
        thread = self._fetch_session(conn, stored["session_id"])
        if thread is None:
            raise TopicNotFound(stored["session_id"])
        return ThreadPostResult(
            session_id=stored["session_id"],
            message_id=stored["message_id"],
            seq=int(stored["seq"]),
            replayed=True,
            topic_created=bool(stored["topic_created"]),
            thread=thread,
            title=stored["title"],
        )

    @staticmethod
    def _record_post_receipt_on(
        conn: Connection, producer_id: str, operation_key: str, fingerprint: str, result: ThreadPostResult
    ) -> None:
        conn.execute(
            sa.text(
                "INSERT INTO agent_thread_post_receipts "
                "(producer_key, producer_id, session_id, fingerprint, message_id, seq, response, created_at) "
                "VALUES (:key, :pid, :sid, :fp, :mid, :seq, :response, :now)"
            ),
            {
                "key": f"{producer_id}:{operation_key}",
                "pid": producer_id,
                "sid": result.session_id,
                "fp": fingerprint,
                "mid": result.message_id,
                "seq": result.seq,
                "response": json.dumps(
                    {
                        "session_id": result.session_id,
                        "message_id": result.message_id,
                        "seq": result.seq,
                        "topic_created": result.topic_created,
                        "title": result.title,
                    }
                ),
                "now": datetime.now(UTC),
            },
        )

    def post_to_thread(
        self,
        *,
        producer_id: str,
        operation_key: str,
        fingerprint: str,
        from_session_id: str,
        user_email: str,
        agent_id: str,
        content: str,
        topic_id: str | None,
        new_topic_title: str | None,
        new_session_id: str,
        new_main_session_id: str,
        topic_limit: int,
        max_posts_per_run: int,
    ) -> ThreadPostResult:
        with self._engine.begin() as conn:
            return self.post_to_thread_on(
                conn,
                producer_id=producer_id,
                operation_key=operation_key,
                fingerprint=fingerprint,
                from_session_id=from_session_id,
                user_email=user_email,
                agent_id=agent_id,
                content=content,
                topic_id=topic_id,
                new_topic_title=new_topic_title,
                new_session_id=new_session_id,
                new_main_session_id=new_main_session_id,
                topic_limit=topic_limit,
                max_posts_per_run=max_posts_per_run,
            )

    def post_to_thread_on(
        self,
        conn: Connection,
        *,
        producer_id: str,
        operation_key: str,
        fingerprint: str,
        from_session_id: str,
        user_email: str,
        agent_id: str,
        content: str,
        topic_id: str | None,
        new_topic_title: str | None,
        new_session_id: str,
        new_main_session_id: str,
        topic_limit: int,
        max_posts_per_run: int,
    ) -> ThreadPostResult:
        producer_key = f"{producer_id}:{operation_key}"
        self._lock_pair(conn, user_email, agent_id)
        receipt = self._post_receipt_on(conn, producer_key, fingerprint, operation_key)
        if receipt is not None:
            return receipt
        posted = int(
            conn.execute(
                sa.text("SELECT COUNT(*) FROM agent_thread_post_receipts WHERE producer_id = :pid"),
                {"pid": producer_id},
            ).scalar()
            or 0
        )
        if posted >= max_posts_per_run:
            raise PostRateLimited(max_posts_per_run)
        topic_created = False
        if topic_id is not None:
            destination = self._fetch_session(conn, topic_id, lock=True)
            if (
                destination is None
                or destination.agent_thread != TOPIC_THREAD
                or destination.user_email != user_email
                or destination.agent_id != agent_id
            ):
                raise TopicNotFound(topic_id)
        elif new_topic_title is not None:
            destination = self._create_topic_on(
                conn,
                session_id=new_session_id,
                main_session_id=new_main_session_id,
                user_email=user_email,
                agent_id=agent_id,
                title=new_topic_title,
                created_by="agent",
                limit=topic_limit,
            )
            topic_created = True
        else:
            destination = self._ensure_main_on(conn, new_session_id, user_email, agent_id)
        if destination.id == from_session_id:
            raise OwnThread(destination.id)
        post = self.append_agent_post(
            conn,
            session_id=destination.id,
            content=content,
            client_msg_id=f"{AGENT_POST_KEY_PREFIX}{producer_key}",
        )
        thread = self._fetch_session(conn, destination.id)
        assert thread is not None
        result = ThreadPostResult(
            session_id=destination.id,
            message_id=post.message.id,
            seq=post.seq,
            replayed=False,
            topic_created=topic_created,
            thread=thread,
            title=destination.title,
        )
        self._record_post_receipt_on(conn, producer_id, operation_key, fingerprint, result)
        return result
