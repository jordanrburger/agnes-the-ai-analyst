from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine

from src.models.session_failure_issues import SessionFailureIssue, SessionFailureIssueConversation

_RUN_LOCK_NAME = "session-failure-issues"


class SessionFailureIssuesPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @contextmanager
    def exclusive_run(self) -> Iterator[bool]:
        conn = self._engine.connect()
        try:
            acquired = bool(
                conn.execute(sa.text("SELECT pg_try_advisory_lock(hashtext(:name))"), {"name": _RUN_LOCK_NAME}).scalar()
            )
            conn.commit()
            try:
                yield acquired
            finally:
                if acquired:
                    conn.execute(sa.text("SELECT pg_advisory_unlock(hashtext(:name))"), {"name": _RUN_LOCK_NAME})
                    conn.commit()
        finally:
            conn.close()

    def open_issue_for(self, cluster_key: str, created_by: str, source_surface: str) -> dict[str, Any] | None:
        stmt = sa.text(
            """
            SELECT * FROM issue_reports
            WHERE created_by = :created_by
              AND source_surface = :source_surface
              AND context_json ->> 'session_analysis_cluster' = :cluster_key
              AND status <> 'resolved'
              AND NOT external_replies_closed
            ORDER BY created_at DESC
            LIMIT 1
            """
        )
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    stmt, {"created_by": created_by, "source_surface": source_surface, "cluster_key": cluster_key}
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def attached_to_open_issues(
        self, created_by: str, source_surface: str, failure_types: Sequence[str], since: datetime
    ) -> dict[str, str]:
        stmt = sa.text(
            """
            SELECT l.cluster_key, l.attached FROM session_failure_issues l
            JOIN issue_reports r ON r.id = l.issue_id
            WHERE r.created_by = :created_by
              AND r.source_surface = :source_surface
              AND l.failure_type = ANY(:failure_types)
              AND r.status <> 'resolved'
              AND NOT r.external_replies_closed
            ORDER BY l.filed_at, l.cluster_key
            """
        )
        taken: dict[str, str] = {}
        with self._engine.connect() as conn:
            params = {"created_by": created_by, "source_surface": source_surface, "failure_types": list(failure_types)}
            rows = conn.execute(stmt, params).mappings()
            for row in rows:
                for key, seen in (row["attached"] or {}).items():
                    if datetime.fromisoformat(seen) >= since:
                        taken.setdefault(key, row["cluster_key"])
        return taken

    def record_conversations(self, issue_id: str, conversations: Sequence[dict[str, Any]], *, now: datetime) -> None:
        if not conversations:
            return
        values = [
            {
                "issue_id": issue_id,
                "source": row["source"],
                "thread_id": row["thread_id"],
                "ended_at": row["ended_at"],
                "attached_at": now,
            }
            for row in conversations
        ]
        insert = pg_insert(SessionFailureIssueConversation).values(values)
        stmt = insert.on_conflict_do_update(
            index_elements=["issue_id", "source", "thread_id"],
            set_={
                "ended_at": sa.func.greatest(SessionFailureIssueConversation.ended_at, insert.excluded.ended_at),
                "attached_at": insert.excluded.attached_at,
            },
        )
        with self._engine.begin() as conn:
            conn.execute(stmt)

    def conversations_for_issue(self, issue_id: str, limit: int) -> list[dict[str, Any]]:
        table = SessionFailureIssueConversation.__table__
        stmt = (
            sa.select(table.c.source, table.c.thread_id, table.c.ended_at)
            .where(table.c.issue_id == issue_id)
            .order_by(table.c.ended_at.desc(), table.c.thread_id)
            .limit(limit)
        )
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]

    def get(self, cluster_key: str) -> dict[str, Any] | None:
        table = SessionFailureIssue.__table__
        with self._engine.connect() as conn:
            row = conn.execute(sa.select(table).where(table.c.cluster_key == cluster_key)).mappings().first()
        return dict(row) if row else None

    def link(
        self,
        *,
        cluster_key: str,
        failure_type: str,
        subject: str,
        issue_id: str,
        attached: dict[str, str],
        now: datetime,
    ) -> None:
        stmt = pg_insert(SessionFailureIssue).values(
            cluster_key=cluster_key,
            failure_type=failure_type,
            subject=subject,
            issue_id=issue_id,
            attached=attached,
            filed_at=now,
            updated_at=now,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["cluster_key"],
            set_={
                "issue_id": stmt.excluded.issue_id,
                "attached": stmt.excluded.attached,
                "filed_at": stmt.excluded.filed_at,
                "updated_at": stmt.excluded.updated_at,
            },
        )
        with self._engine.begin() as conn:
            conn.execute(stmt)

    def set_attached(self, cluster_key: str, attached: dict[str, str], *, now: datetime) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.update(SessionFailureIssue)
                .where(SessionFailureIssue.cluster_key == cluster_key)
                .values(attached=attached, updated_at=now)
            )
