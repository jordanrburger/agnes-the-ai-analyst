from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection, Engine

from src.brain_testing.visibility import visible, visible_sql, with_run
from src.models.memory_signals import MemoryOpenQuestion, MemoryOpenQuestionGroup
from src.corporate_memory.scope import MemoryReader
from src.repositories.session_taxonomy_pg import not_private_sql

QUESTION_ANSWERED = "answered"
QUESTION_DISMISSED = "dismissed"
QUESTION_DECIDED = "decided"
QUESTION_DECISIONS = (QUESTION_ANSWERED, QUESTION_DISMISSED, QUESTION_DECIDED)


def question_key_sql(column: str) -> str:
    return f"lower(regexp_replace(btrim({column}), '\\s+', ' ', 'g'))"


def _signals():
    return (
        "SELECT ms.source, ms.thread_id, ms.user_id, ms.subject, ms.conversation_end, ms.created_at, ms.prompt_version, "
        "ms.audience_hint, "
        f"{question_key_sql('ms.subject')} AS k FROM memory_signals ms "
        f"WHERE {visible_sql('ms')} AND ms.signal_kind = 'knowledge_missing' AND ms.prompt_version <= :pv "
        "AND ms.withdrawn_at IS NULL AND ms.owner_user_id IS NULL "
        "AND ms.origin NOT IN ('personal_capture', 'personal_decline', 'agent_capture', 'agent_decline') "
        "AND ms.prompt_version = coalesce((SELECT max(c.prompt_version) FROM memory_signal_captures c "
        f"WHERE {visible_sql('c')} AND c.source = ms.source AND c.thread_id = ms.thread_id "
        "AND c.status = 'complete' "
        "AND c.prompt_version <= :pv), ms.prompt_version) "
        f"AND NOT EXISTS (SELECT 1 FROM memory_signal_placements p WHERE {visible_sql('p')} "
        "AND p.signal_id = ms.id AND p.place <> 'question') "
        f"AND {not_private_sql('ms')}"
    )


_UNCONSIDERED = (
    "EXISTS (SELECT 1 FROM s WHERE s.k = g.k AND s.created_at > q.decided_at AND NOT "
    "(q.considered_threads @> jsonb_build_array(s.source || '/' || s.thread_id)))"
)


def _groups():
    return sa.text(
        f"WITH s AS ({_signals()}), "
        "g AS (SELECT k, left(encode(sha256(convert_to(k, 'UTF8')), 'hex'), 16) AS question_id, "
        "(array_agg(subject ORDER BY created_at DESC))[1] AS subject, count(*) AS signals, "
        "count(DISTINCT user_id) AS distinct_users, count(DISTINCT (source, thread_id)) AS conversations, "
        "min(created_at) AS first_seen_at, max(created_at) AS last_seen_at FROM s GROUP BY k), "
        "d AS (SELECT g.*, q.status AS decided_status, q.decided_by, q.decided_at, q.answer_signal_id, q.note, "
        "q.decision_id, coalesce(q.considered_threads, '[]'::jsonb) AS considered_threads, "
        f"q.question_key IS NOT NULL AND {_UNCONSIDERED} AS reopened "
        f"FROM g LEFT JOIN memory_open_questions q ON q.question_key = g.k AND {visible_sql('q')}) "
        "SELECT d.*, (SELECT coalesce(jsonb_agg(x), '[]'::jsonb) FROM (SELECT s.source, s.thread_id, "
        "s.conversation_end FROM s WHERE s.k = d.k ORDER BY s.created_at DESC LIMIT 3) x) AS samples, "
        "(SELECT coalesce(jsonb_object_agg(v.prompt_version, v.n), '{}'::jsonb) FROM (SELECT s.prompt_version, "
        "count(*) AS n FROM s WHERE s.k = d.k GROUP BY s.prompt_version) v) AS versions "
        "FROM d ORDER BY d.distinct_users DESC, d.last_seen_at DESC, d.question_id"
    )


def _membership():
    return sa.text(
        f"WITH s AS ({_signals()}) SELECT s.k, s.user_id, s.audience_hint, s.source || '/' || s.thread_id AS thread, "
        "s.created_at, p.topic_id, p.topic_name FROM s "
        "LEFT JOIN session_conversation_paths p ON p.source = s.source AND p.thread_id = s.thread_id"
    )


def _conversations():
    return sa.text(
        f"WITH s AS ({_signals()}) SELECT s.k, s.source, s.thread_id, s.user_id, s.conversation_end, s.created_at, "
        "s.prompt_version, p.topic_id, p.topic_name FROM s "
        "LEFT JOIN session_conversation_paths p ON p.source = s.source AND p.thread_id = s.thread_id "
        "WHERE s.k = ANY(:keys) ORDER BY s.created_at DESC, s.source, s.thread_id"
    )


class MemoryOpenQuestionsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._table = MemoryOpenQuestion.__table__
        self._groups = MemoryOpenQuestionGroup.__table__

    def questions(self, *, prompt_version: int, reader: MemoryReader) -> list[dict[str, Any]]:
        reader.require_organisation()
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(_groups(), with_run({"pv": prompt_version}))]

    def membership(self, *, prompt_version: int, reader: MemoryReader) -> list[dict[str, Any]]:
        reader.require_organisation()
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(_membership(), with_run({"pv": prompt_version}))]

    def placements(self, *, reader: MemoryReader) -> dict[str, dict[str, Any]]:
        reader.require_organisation()
        with self._engine.connect() as conn:
            return {
                r.question_key: dict(r._mapping)
                for r in conn.execute(sa.select(self._groups).where(visible(self._groups)))
            }

    def conversations(
        self, question_keys: Sequence[str], *, prompt_version: int, reader: MemoryReader
    ) -> list[dict[str, Any]]:
        reader.require_organisation()
        if not question_keys:
            return []
        params = {"pv": prompt_version, "keys": list(question_keys)}
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(_conversations(), with_run(params))]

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
        stmt = sa.select(self._table).where(self._table.c.question_key == question_key, visible(self._table))
        with self._conn(conn) as c:
            row = c.execute(stmt.with_for_update()).first()
            return dict(row._mapping) if row else None

    @contextmanager
    def question_lock(self, question_id: str) -> Iterator[bool]:
        key = {"key": f"open-question:{question_id}"}
        with self._engine.connect() as conn:
            acquired = bool(conn.execute(sa.text("SELECT pg_try_advisory_lock(hashtext(:key))"), key).scalar())
            try:
                yield acquired
            finally:
                if acquired:
                    conn.execute(sa.text("SELECT pg_advisory_unlock(hashtext(:key))"), key)
                conn.commit()

    @contextmanager
    def _conn(self, conn: Connection | None) -> Iterator[Connection]:
        if conn is not None:
            yield conn
            return
        with self._engine.begin() as own:
            yield own

    def delete(self, question_keys: Sequence[str], *, conn: Connection | None = None) -> int:
        if not question_keys:
            return 0
        with self._conn(conn) as c:
            stmt = sa.delete(self._table).where(self._table.c.question_key.in_(list(question_keys)))
            return c.execute(stmt).rowcount or 0

    def pin(
        self, question_keys: Sequence[str], group_id: str, *, updated_by: str | None, conn: Connection | None = None
    ) -> None:
        self._place(question_keys, {"group_id": group_id, "split": False}, updated_by, conn)

    def set_split(
        self, question_key: str, split: bool, *, updated_by: str | None, conn: Connection | None = None
    ) -> None:
        self._place([question_key], {"group_id": None, "split": split}, updated_by, conn)

    def set_domain(
        self,
        question_keys: Sequence[str],
        domain_id: str | None,
        *,
        updated_by: str | None,
        conn: Connection | None = None,
    ) -> None:
        self._place(question_keys, {"domain_id": domain_id}, updated_by, conn)

    def _place(
        self, question_keys: Sequence[str], values: dict[str, Any], updated_by: str | None, conn: Connection | None
    ) -> None:
        keys = sorted(set(question_keys))
        if not keys:
            return
        stamped = {**values, "updated_by": updated_by, "updated_at": sa.func.now()}
        stmt = pg_insert(self._groups).values([{"question_key": key, **stamped} for key in keys])
        stmt = stmt.on_conflict_do_update(
            index_elements=[self._groups.c.question_key], set_={name: stmt.excluded[name] for name in stamped}
        )
        with self._conn(conn) as c:
            c.execute(stmt)

    def transaction(self) -> Any:
        return self._engine.begin()
