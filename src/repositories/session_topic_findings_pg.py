from __future__ import annotations

import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from typing import Any, cast

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.models.session_taxonomy import SessionTaxonomyNode
from src.models.session_topic_findings import SessionTopicFinding
from src.repositories.memory_signals_pg import KNOWLEDGE_MISSING_KIND
from src.repositories.session_taxonomy_pg import CURRENT_SIGNAL_SQL, HEALTH_LEVELS, not_private_sql
from src.session_analysis.topic_findings import (
    LIVE_STATUSES,
    LOW_SUCCESS,
    RECURRING_MISSING_KNOWLEDGE,
    STATUS_ACTED,
    STATUS_DISMISSED,
    STATUS_OPEN,
    STATUS_RESOLVED,
    TEACHING_KINDS,
)

_RUN_LOCK_NAME = "session-topic-findings"
DISMISSABLE = (STATUS_OPEN, STATUS_ACTED)


class FindingNotDismissable(Exception):
    def __init__(self, status: str) -> None:
        super().__init__(f"a {status} finding cannot be dismissed")
        self.status = status


def _conv_sql(path_column: str) -> str:
    return (
        "SELECT f.source, f.thread_id, f.user_id, f.task_succeeded, f.is_technical_failure, f.conversation_end, "
        f"p.{path_column} AS node_id FROM session_conversation_paths p "
        "JOIN session_facets f ON f.source = p.source AND f.thread_id = p.thread_id "
        f"WHERE p.placement = 'placed' AND p.{path_column} IS NOT NULL AND f.is_probe IS FALSE "
        "AND f.conversation_end >= :since AND f.conversation_end < :until "
        f"AND {not_private_sql('f')}"
    )


def _signal_family_sql() -> str:
    return f"CASE WHEN ms.signal_kind = '{KNOWLEDGE_MISSING_KIND}' THEN 'missing' ELSE 'teaching' END"


_BASELINE = sa.text(
    "WITH conv AS (SELECT f.source, f.thread_id, f.task_succeeded FROM session_facets f "
    "WHERE f.is_probe IS FALSE AND f.conversation_end >= :since AND f.conversation_end < :until "
    f"AND {not_private_sql('f')}) "
    "SELECT (SELECT count(*) FROM conv) AS conversations, "
    "(SELECT count(*) FROM conv WHERE task_succeeded) AS succeeded, "
    "(SELECT count(*) FROM conv c JOIN memory_signals ms ON ms.source = c.source AND ms.thread_id = c.thread_id "
    f"WHERE {CURRENT_SIGNAL_SQL} AND ms.signal_kind = ANY(:teaching)) AS teaching_signals"
)


def _signal_stats_sql(path_column: str) -> sa.TextClause:
    return sa.text(
        f"WITH conv AS ({_conv_sql(path_column)}) "
        f"SELECT c.node_id, {_signal_family_sql()} AS family, count(*) AS signals, "
        "count(DISTINCT c.user_id) AS users FROM conv c JOIN memory_signals ms ON ms.source = c.source "
        f"AND ms.thread_id = c.thread_id WHERE {CURRENT_SIGNAL_SQL} AND ms.signal_kind = ANY(:kinds) "
        "GROUP BY c.node_id, family"
    )


def _evidence_sql(path_column: str, kind: str) -> sa.TextClause:
    if kind == LOW_SUCCESS:
        return sa.text(
            f"WITH conv AS ({_conv_sql(path_column)}) SELECT c.source, c.thread_id FROM conv c "
            "WHERE c.node_id = :node_id AND NOT c.task_succeeded AND NOT c.is_technical_failure "
            "ORDER BY c.conversation_end DESC, c.source, c.thread_id LIMIT :limit"
        )
    return sa.text(
        f"WITH conv AS ({_conv_sql(path_column)}) SELECT c.source, c.thread_id FROM conv c "
        "WHERE c.node_id = :node_id AND EXISTS (SELECT 1 FROM memory_signals ms WHERE ms.source = c.source "
        f"AND ms.thread_id = c.thread_id AND {CURRENT_SIGNAL_SQL} AND ms.signal_kind = ANY(:kinds)) "
        "ORDER BY c.conversation_end DESC, c.source, c.thread_id LIMIT :limit"
    )


_VISIBLE_EVIDENCE = sa.text(
    "SELECT k FROM (SELECT k, split_part(k, '/', 1) AS source, substr(k, length(split_part(k, '/', 1)) + 2) "
    "AS thread_id FROM unnest(CAST(:keys AS text[])) AS k) e "
    f"WHERE {not_private_sql('e')}"
)


def _signal_kinds(kind: str) -> list[str]:
    return [KNOWLEDGE_MISSING_KIND] if kind == RECURRING_MISSING_KNOWLEDGE else list(TEACHING_KINDS)


class SessionTopicFindingsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._table = cast(sa.Table, SessionTopicFinding.__table__)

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

    @contextmanager
    def transaction(self) -> Iterator[Connection]:
        with self._engine.begin() as conn:
            yield conn

    def baseline(self, *, since: datetime, until: datetime) -> dict[str, int]:
        params = {"since": since, "until": until, "teaching": list(TEACHING_KINDS)}
        with self._engine.connect() as conn:
            row = conn.execute(_BASELINE, params).mappings().one()
        return {key: int(row[key] or 0) for key in ("conversations", "succeeded", "teaching_signals")}

    def signal_stats(self, *, level: str, since: datetime, until: datetime) -> dict[str, dict[str, int]]:
        params = {
            "since": since,
            "until": until,
            "kinds": [KNOWLEDGE_MISSING_KIND, *TEACHING_KINDS],
        }
        stats: dict[str, dict[str, int]] = {}
        with self._engine.connect() as conn:
            for row in conn.execute(_signal_stats_sql(HEALTH_LEVELS[level]), params).mappings():
                entry = stats.setdefault(row["node_id"], {})
                entry[f"{row['family']}_signals"] = int(row["signals"])
                entry[f"{row['family']}_users"] = int(row["users"])
        return stats

    def evidence(
        self, *, level: str, node_id: str, kind: str, since: datetime, until: datetime, limit: int
    ) -> list[str]:
        params = {"since": since, "until": until, "node_id": node_id, "limit": limit, "kinds": _signal_kinds(kind)}
        with self._engine.connect() as conn:
            rows = conn.execute(_evidence_sql(HEALTH_LEVELS[level], kind), params).all()
        return [f"{row.source}/{row.thread_id}" for row in rows]

    def latest(self) -> dict[tuple[str, str], dict[str, Any]]:
        t = self._table
        stmt = (
            sa.select(t)
            .distinct(t.c.node_id, t.c.kind)
            .order_by(t.c.node_id, t.c.kind, t.c.detected_at.desc(), t.c.id.desc())
        )
        with self._engine.connect() as conn:
            return {(row["node_id"], row["kind"]): dict(row) for row in conn.execute(stmt).mappings()}

    def open(
        self,
        *,
        node_id: str,
        kind: str,
        window_start: datetime,
        window_end: datetime,
        metrics: dict[str, Any],
        evidence: list[str],
        now: datetime,
    ) -> str:
        finding_id = uuid.uuid4().hex
        with self._engine.begin() as conn:
            conn.execute(
                sa.insert(self._table).values(
                    id=finding_id,
                    node_id=node_id,
                    kind=kind,
                    window_start=window_start,
                    window_end=window_end,
                    metrics=metrics,
                    evidence=evidence,
                    status=STATUS_OPEN,
                    detected_at=now,
                    updated_at=now,
                )
            )
        return finding_id

    def hold(self, finding_id: str, *, window_end: datetime, now: datetime) -> None:
        t = self._table
        with self._engine.begin() as conn:
            conn.execute(
                sa.update(t)
                .where(t.c.id == finding_id, t.c.status.in_(LIVE_STATUSES))
                .values(window_end=window_end, updated_at=now)
            )

    def resolve(self, finding_id: str, *, now: datetime) -> None:
        t = self._table
        with self._engine.begin() as conn:
            conn.execute(
                sa.update(t)
                .where(t.c.id == finding_id, t.c.status.in_(DISMISSABLE))
                .values(status=STATUS_RESOLVED, updated_at=now)
            )

    def dismiss(self, finding_id: str, *, user_id: str, now: datetime) -> dict[str, Any] | None:
        t = self._table
        with self._engine.begin() as conn:
            status = conn.execute(sa.select(t.c.status).where(t.c.id == finding_id).with_for_update()).scalar()
            if status is None:
                return None
            if status not in DISMISSABLE:
                raise FindingNotDismissable(status)
            conn.execute(
                sa.update(t)
                .where(t.c.id == finding_id)
                .values(status=STATUS_DISMISSED, dismissed_by=user_id, updated_at=now)
            )
        return self.get(finding_id)

    def _listing(self) -> sa.Select:
        t = self._table
        n = SessionTaxonomyNode.__table__
        return sa.select(
            t,
            n.c.level.label("level"),
            n.c.name.label("node_name"),
            n.c.parent_id.label("parent_id"),
            n.c.status.label("node_status"),
        ).select_from(t.join(n, n.c.id == t.c.node_id))

    def _visible(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        keys = sorted({key for row in rows for key in row.get("evidence") or []})
        if not keys:
            return rows
        with self._engine.connect() as conn:
            visible = {row.k for row in conn.execute(_VISIBLE_EVIDENCE, {"keys": keys})}
        return [{**row, "evidence": [key for key in row.get("evidence") or [] if key in visible]} for row in rows]

    def get(self, finding_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(self._listing().where(self._table.c.id == finding_id)).mappings().first()
        return self._visible([dict(row)])[0] if row else None

    def findings(
        self,
        *,
        statuses: Sequence[str] | None = None,
        kinds: Sequence[str] | None = None,
        level: str | None = None,
        node_id: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        t = self._table
        n = SessionTaxonomyNode.__table__
        stmt = self._listing()
        if statuses:
            stmt = stmt.where(t.c.status.in_(list(statuses)))
        if kinds:
            stmt = stmt.where(t.c.kind.in_(list(kinds)))
        if level:
            stmt = stmt.where(n.c.level == level)
        if node_id:
            stmt = stmt.where(t.c.node_id == node_id)
        stmt = stmt.order_by(t.c.detected_at.desc(), t.c.id).limit(limit)
        with self._engine.connect() as conn:
            rows = [dict(row) for row in conn.execute(stmt).mappings()]
        return self._visible(rows)

    def counts(self) -> dict[str, dict[str, int]]:
        t = self._table
        stmt = sa.select(t.c.status, t.c.kind, sa.func.count()).group_by(t.c.status, t.c.kind)
        counts: dict[str, dict[str, int]] = {}
        with self._engine.connect() as conn:
            for status, kind, count in conn.execute(stmt):
                counts.setdefault(status, {})[kind] = int(count)
        return counts

    def flagged_topics(self, kind: str) -> dict[str, str]:
        stmt = sa.text(
            "SELECT DISTINCT ON (topic_id) topic_id, finding_id FROM ("
            "SELECT f.node_id AS topic_id, f.id AS finding_id, f.detected_at FROM session_topic_findings f "
            "JOIN session_taxonomy_nodes n ON n.id = f.node_id WHERE f.status = ANY(:statuses) "
            "AND f.kind = :kind AND n.level = 'topic' "
            "UNION ALL SELECT child.id, f.id, f.detected_at FROM session_topic_findings f "
            "JOIN session_taxonomy_nodes n ON n.id = f.node_id "
            "JOIN session_taxonomy_nodes child ON child.parent_id = n.id AND child.level = 'topic' "
            "WHERE f.status = ANY(:statuses) AND f.kind = :kind AND n.level = 'category'"
            ") x ORDER BY topic_id, detected_at DESC, finding_id"
        )
        params = {"kind": kind, "statuses": list(DISMISSABLE)}
        with self._engine.connect() as conn:
            return {row.topic_id: row.finding_id for row in conn.execute(stmt, params)}

    def for_threads(self, threads: Sequence[tuple[str, str]], kind: str) -> list[dict[str, Any]]:
        if not threads:
            return []
        stmt = sa.text(
            "WITH t AS (SELECT * FROM unnest(CAST(:sources AS text[]), CAST(:threads AS text[])) AS x(source, thread_id)), "
            "paths AS (SELECT p.topic_id, p.category_id, count(*) AS conversations FROM t "
            "JOIN session_conversation_paths p ON p.source = t.source AND p.thread_id = t.thread_id "
            f"WHERE p.placement = 'placed' AND {not_private_sql('p')} GROUP BY p.topic_id, p.category_id) "
            "SELECT f.id, f.node_id, f.kind, f.status, f.detected_at, n.level, n.name AS node_name, "
            "sum(paths.conversations) AS conversations FROM session_topic_findings f "
            "JOIN session_taxonomy_nodes n ON n.id = f.node_id "
            "JOIN paths ON paths.topic_id = f.node_id OR paths.category_id = f.node_id "
            "WHERE f.kind = :kind AND f.status = ANY(:statuses) "
            "GROUP BY f.id, n.level, n.name ORDER BY sum(paths.conversations) DESC, f.detected_at DESC, f.id"
        )
        params = {
            "sources": [source for source, _ in threads],
            "threads": [thread for _, thread in threads],
            "kind": kind,
            "statuses": list(DISMISSABLE),
        }
        with self._engine.connect() as conn:
            return [dict(row) for row in conn.execute(stmt, params).mappings()]

    def undrafted(self, *, kind: str, limit: int) -> list[dict[str, Any]]:
        t = self._table
        n = SessionTaxonomyNode.__table__
        stmt = (
            self._listing()
            .add_columns(n.c.description.label("node_description"))
            .where(
                t.c.status == STATUS_OPEN,
                t.c.kind == kind,
                t.c.routing.is_(None),
                t.c.proposal_id.is_(None),
                n.c.level == "topic",
                n.c.status == "active",
            )
            .order_by(t.c.detected_at, t.c.id)
            .limit(limit)
        )
        with self._engine.connect() as conn:
            return [dict(row) for row in conn.execute(stmt).mappings()]

    def facets_for(self, keys: Sequence[str]) -> list[dict[str, Any]]:
        pairs = [key.split("/", 1) for key in keys if "/" in key]
        if not pairs:
            return []
        stmt = sa.text(
            "WITH k AS (SELECT * FROM unnest(CAST(:sources AS text[]), CAST(:threads AS text[])) AS x(source, thread_id)) "
            "SELECT f.task_label, f.task_summary, f.improvement_suggestion, f.failure_type FROM k "
            "JOIN session_facets f ON f.source = k.source AND f.thread_id = k.thread_id "
            "ORDER BY f.conversation_end DESC, f.source, f.thread_id"
        )
        params = {"sources": [p[0] for p in pairs], "threads": [p[1] for p in pairs]}
        with self._engine.connect() as conn:
            return [dict(row) for row in conn.execute(stmt, params).mappings()]

    def succeeded_samples(self, *, node_id: str, since: datetime, until: datetime, limit: int) -> list[dict[str, Any]]:
        stmt = sa.text(
            "SELECT f.task_label, f.task_summary, f.improvement_suggestion FROM session_conversation_paths p "
            "JOIN session_facets f ON f.source = p.source AND f.thread_id = p.thread_id "
            "WHERE p.placement = 'placed' AND p.topic_id = :node_id AND f.is_probe IS FALSE AND f.task_succeeded "
            "AND f.conversation_end >= :since AND f.conversation_end < :until "
            "ORDER BY f.conversation_end DESC, f.source, f.thread_id LIMIT :limit"
        )
        params = {"node_id": node_id, "since": since, "until": until, "limit": limit}
        with self._engine.connect() as conn:
            return [dict(row) for row in conn.execute(stmt, params).mappings()]

    def missing_knowledge(self, *, node_id: str, since: datetime, until: datetime, limit: int) -> list[str]:
        stmt = sa.text(
            "SELECT ms.statement FROM session_conversation_paths p "
            "JOIN session_facets f ON f.source = p.source AND f.thread_id = p.thread_id "
            "JOIN memory_signals ms ON ms.source = p.source AND ms.thread_id = p.thread_id "
            "WHERE p.placement = 'placed' AND p.topic_id = :node_id AND f.is_probe IS FALSE "
            "AND f.conversation_end >= :since AND f.conversation_end < :until "
            f"AND {CURRENT_SIGNAL_SQL} AND ms.signal_kind = :kind AND coalesce(ms.statement, '') <> '' "
            "GROUP BY ms.statement ORDER BY max(f.conversation_end) DESC, ms.statement LIMIT :limit"
        )
        params = {"node_id": node_id, "since": since, "until": until, "limit": limit, "kind": KNOWLEDGE_MISSING_KIND}
        with self._engine.connect() as conn:
            return [str(row.statement) for row in conn.execute(stmt, params)]

    def set_routing(
        self, finding_id: str, *, routing: dict[str, Any], proposal_id: str | None, now: datetime, conn: Connection
    ) -> bool:
        t = self._table
        values: dict[str, Any] = {"routing": routing, "updated_at": now}
        if proposal_id is not None:
            values.update(proposal_id=proposal_id, status=STATUS_ACTED)
        result = conn.execute(
            sa.update(t)
            .where(t.c.id == finding_id, t.c.status == STATUS_OPEN, t.c.routing.is_(None), t.c.proposal_id.is_(None))
            .values(**values)
        )
        return result.rowcount == 1
