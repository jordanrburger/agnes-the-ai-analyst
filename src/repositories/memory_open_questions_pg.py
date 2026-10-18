from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection, Engine

from src.models.memory_signals import MemoryOpenQuestion
from src.corporate_memory.scope import MemoryReader

QUESTION_ANSWERED = "answered"
QUESTION_DISMISSED = "dismissed"
QUESTION_DECIDED = "decided"
QUESTION_DECISIONS = (QUESTION_ANSWERED, QUESTION_DISMISSED, QUESTION_DECIDED)


def question_key_sql(column: str) -> str:
    return f"lower(regexp_replace(btrim({column}), '\\s+', ' ', 'g'))"


_SIGNALS = (
    "SELECT ms.source, ms.thread_id, ms.user_id, ms.subject, ms.conversation_end, ms.created_at, ms.prompt_version, "
    f"{question_key_sql('ms.subject')} AS k FROM memory_signals ms "
    "WHERE ms.signal_kind = 'knowledge_missing' AND ms.prompt_version <= :pv AND ms.withdrawn_at IS NULL "
    "AND ms.owner_user_id IS NULL "
    "AND ms.origin NOT IN ('personal_capture', 'personal_decline', 'agent_capture', 'agent_decline') "
    "AND ms.prompt_version = coalesce((SELECT max(c.prompt_version) FROM memory_signal_captures c "
    "WHERE c.source = ms.source AND c.thread_id = ms.thread_id AND c.status = 'complete' "
    "AND c.prompt_version <= :pv), ms.prompt_version)"
)
_UNCONSIDERED = (
    "EXISTS (SELECT 1 FROM s WHERE s.k = g.k AND s.created_at > q.decided_at AND NOT "
    "(q.considered_threads @> jsonb_build_array(s.source || '/' || s.thread_id)))"
)
_OPEN_COUNT = sa.text(
    f"WITH s AS ({_SIGNALS}), g AS (SELECT DISTINCT k FROM s) "
    "SELECT count(*) FROM g LEFT JOIN memory_open_questions q ON q.question_key = g.k "
    f"WHERE q.question_key IS NULL OR {_UNCONSIDERED}"
)
_GROUPS = sa.text(
    f"WITH s AS ({_SIGNALS}), "
    "g AS (SELECT k, left(encode(sha256(convert_to(k, 'UTF8')), 'hex'), 16) AS question_id, "
    "(array_agg(subject ORDER BY created_at DESC))[1] AS subject, count(*) AS signals, "
    "count(DISTINCT user_id) AS distinct_users, count(DISTINCT (source, thread_id)) AS conversations, "
    "min(created_at) AS first_seen_at, max(created_at) AS last_seen_at FROM s GROUP BY k), "
    "d AS (SELECT g.*, q.status AS decided_status, q.decided_by, q.decided_at, q.answer_signal_id, q.note, "
    "q.decision_id, "
    f"q.question_key IS NOT NULL AND {_UNCONSIDERED} AS reopened "
    "FROM g LEFT JOIN memory_open_questions q ON q.question_key = g.k) "
    "SELECT d.*, (SELECT coalesce(jsonb_agg(x), '[]'::jsonb) FROM (SELECT s.source, s.thread_id, "
    "s.conversation_end FROM s WHERE s.k = d.k ORDER BY s.created_at DESC LIMIT 3) x) AS samples, "
    "(SELECT coalesce(jsonb_object_agg(v.prompt_version, v.n), '{}'::jsonb) FROM (SELECT s.prompt_version, "
    "count(*) AS n FROM s WHERE s.k = d.k GROUP BY s.prompt_version) v) AS versions "
    "FROM d WHERE (:include_decided OR d.decided_status IS NULL OR d.reopened) "
    "AND (CAST(:question_id AS text) IS NULL OR d.question_id = :question_id) "
    "ORDER BY d.distinct_users DESC, d.last_seen_at DESC, d.question_id LIMIT :limit"
)
_THREADS = sa.text(
    f"WITH s AS ({_SIGNALS}) SELECT DISTINCT source || '/' || thread_id AS thread FROM s WHERE k = :k ORDER BY 1"
)
_TOPICS = sa.text(
    f"WITH s AS ({_SIGNALS}) SELECT s.k, p.topic_id, p.topic_name, "
    "count(DISTINCT (s.source, s.thread_id)) AS conversations FROM s "
    "JOIN session_conversation_paths p ON p.source = s.source AND p.thread_id = s.thread_id "
    "WHERE p.topic_id IS NOT NULL AND s.k = ANY(:keys) GROUP BY s.k, p.topic_id, p.topic_name "
    "ORDER BY s.k, conversations DESC, p.topic_id"
)
_DOMINANT = sa.text(
    f"WITH s AS ({_SIGNALS}), "
    "t AS (SELECT s.k, p.topic_id, count(DISTINCT (s.source, s.thread_id)) AS n FROM s "
    "JOIN session_conversation_paths p ON p.source = s.source AND p.thread_id = s.thread_id "
    "WHERE p.topic_id IS NOT NULL GROUP BY s.k, p.topic_id), "
    "d AS (SELECT DISTINCT ON (k) k, topic_id FROM t ORDER BY k, n DESC, topic_id), "
    "sub AS (SELECT k, (array_agg(subject ORDER BY created_at DESC))[1] AS subject FROM s GROUP BY k) "
    "SELECT d.k, d.topic_id, sub.subject, left(encode(sha256(convert_to(d.k, 'UTF8')), 'hex'), 16) AS question_id "
    "FROM d JOIN sub ON sub.k = d.k WHERE d.topic_id = ANY(:topics) ORDER BY d.topic_id, d.k"
)
_CONVERSATIONS = sa.text(
    f"WITH s AS ({_SIGNALS}) SELECT s.k, s.source, s.thread_id, s.user_id, s.conversation_end, s.created_at, "
    "s.prompt_version, p.topic_id, p.topic_name FROM s "
    "LEFT JOIN session_conversation_paths p ON p.source = s.source AND p.thread_id = s.thread_id "
    "WHERE s.k = ANY(:keys) ORDER BY s.created_at DESC, s.source, s.thread_id"
)


class MemoryOpenQuestionsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._table = MemoryOpenQuestion.__table__

    def groups(
        self,
        *,
        prompt_version: int,
        include_decided: bool,
        limit: int,
        question_id: str | None = None,
        reader: MemoryReader,
    ) -> list[dict[str, Any]]:
        reader.require_organisation()
        params = {"pv": prompt_version, "include_decided": include_decided, "limit": limit, "question_id": question_id}
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(_GROUPS, params)]

    def count_open(self, prompt_version: int, *, reader: MemoryReader) -> int:
        reader.require_organisation()
        with self._engine.connect() as conn:
            return int(conn.execute(_OPEN_COUNT, {"pv": prompt_version}).scalar() or 0)

    def conversations(
        self, question_keys: Sequence[str], *, prompt_version: int, reader: MemoryReader
    ) -> list[dict[str, Any]]:
        reader.require_organisation()
        if not question_keys:
            return []
        params = {"pv": prompt_version, "keys": list(question_keys)}
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(_CONVERSATIONS, params)]

    def topics(self, question_keys: Sequence[str], *, prompt_version: int, reader: MemoryReader) -> list[dict[str, Any]]:
        reader.require_organisation()
        if not question_keys:
            return []
        params = {"pv": prompt_version, "keys": list(question_keys)}
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(_TOPICS, params)]

    def dominant_topics(
        self, topic_ids: Sequence[str], *, prompt_version: int, reader: MemoryReader
    ) -> list[dict[str, Any]]:
        reader.require_organisation()
        if not topic_ids:
            return []
        params = {"pv": prompt_version, "topics": list(topic_ids)}
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(_DOMINANT, params)]

    def threads(self, question_key: str, *, prompt_version: int, reader: MemoryReader) -> list[str]:
        reader.require_organisation()
        with self._engine.connect() as conn:
            return [r[0] for r in conn.execute(_THREADS, {"pv": prompt_version, "k": question_key})]

    def decide(
        self,
        *,
        question_key: str,
        question_id: str,
        status: str,
        decided_by: str | None,
        note: str | None,
        answer_signal_id: str | None,
        considered_threads: Sequence[str],
        decision_id: str | None = None,
        conn: Connection | None = None,
    ) -> dict[str, Any]:
        if status not in QUESTION_DECISIONS:
            raise ValueError(f"unknown_question_status:{status}")
        values = {
            "question_id": question_id,
            "status": status,
            "decided_by": decided_by,
            "decided_at": sa.func.now(),
            "note": note,
            "answer_signal_id": answer_signal_id,
            "considered_threads": sorted(set(considered_threads)),
            "decision_id": decision_id,
        }
        stmt = (
            pg_insert(self._table)
            .values(question_key=question_key, **values)
            .on_conflict_do_update(index_elements=[self._table.c.question_key], set_=values)
            .returning(*self._table.c)
        )
        with self._conn(conn) as c:
            return dict(c.execute(stmt).one()._mapping)

    def repoint_decision(self, old_id: str, new_id: str | None, *, conn: Connection | None = None) -> int:
        t = self._table
        decided = sa.and_(t.c.decision_id == old_id, t.c.status == QUESTION_DECIDED)
        with self._conn(conn) as c:
            if new_id is None:
                return c.execute(sa.delete(t).where(decided)).rowcount or 0
            return c.execute(sa.update(t).where(decided).values(decision_id=new_id)).rowcount or 0

    def get(self, question_key: str, *, conn: Connection | None = None, reader: MemoryReader) -> dict[str, Any] | None:
        reader.require_organisation()
        stmt = sa.select(self._table).where(self._table.c.question_key == question_key)
        with self._conn(conn) as c:
            row = c.execute(stmt.with_for_update()).first()
            return dict(row._mapping) if row else None

    @contextmanager
    def _conn(self, conn: Connection | None) -> Iterator[Connection]:
        if conn is not None:
            yield conn
            return
        with self._engine.begin() as own:
            yield own

    def delete(self, question_key: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(sa.delete(self._table).where(self._table.c.question_key == question_key))
            return result.rowcount == 1
