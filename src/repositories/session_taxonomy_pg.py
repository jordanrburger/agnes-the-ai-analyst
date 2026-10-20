from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy import Connection, Engine, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.models.session_taxonomy import SessionTaxonomyEvent, SessionTaxonomyNode
from src.models.session_topics import SessionTopic, SessionTopicRun
from src.repositories.memory_signals_pg import KNOWLEDGE_MISSING_KIND
from src.session_analysis.fit import cosine_matrix
from src.session_analysis.naming import TOPIC_NAMES_PER_CATEGORY, TaxonomyView, ViewCategory, ViewTheme
from src.session_analysis.signals import ORGANISATION_KINDS
from src.session_analysis.taxonomy import FitCluster, MatchPolicy, TaxonomyMatch, TopicNode, match_fit

PLACEMENTS = ("placed", "unplaced", "probe")
HEALTH_LEVELS = {"topic": "topic_id", "category": "category_id", "theme": "theme_id"}
_HEALTH_SIGNAL_KINDS = tuple(sorted(ORGANISATION_KINDS))


def _health_sql(path_column: str) -> sa.TextClause:
    return sa.text(
        "WITH conv AS (SELECT f.source, f.thread_id, f.user_id, f.task_succeeded, f.is_technical_failure, "
        f"nullif(btrim(f.failure_type), '') AS failure_type, p.{path_column} AS node_id, "
        "EXISTS (SELECT 1 FROM memory_item_usage u WHERE u.source = f.source AND u.thread_id = f.thread_id) "
        "AS attributed FROM session_conversation_paths p "
        "JOIN session_facets f ON f.source = p.source AND f.thread_id = p.thread_id "
        f"WHERE p.placement = 'placed' AND p.{path_column} IS NOT NULL AND f.is_probe IS FALSE "
        "AND f.conversation_end >= :since AND f.conversation_end < :until), "
        "health AS (SELECT node_id, count(*) AS conversations, count(DISTINCT user_id) AS users, "
        "count(*) FILTER (WHERE task_succeeded) AS succeeded, "
        "count(*) FILTER (WHERE NOT task_succeeded) AS failures, "
        "count(*) FILTER (WHERE NOT task_succeeded AND NOT is_technical_failure) AS behavioral_failures, "
        "count(*) FILTER (WHERE attributed) AS attributed FROM conv GROUP BY node_id), "
        "failure_mix AS (SELECT node_id, jsonb_object_agg(failure_type, n) AS mix FROM (SELECT node_id, "
        "failure_type, count(*) AS n FROM conv WHERE NOT task_succeeded AND failure_type IS NOT NULL "
        "GROUP BY node_id, failure_type) x GROUP BY node_id), "
        "signal_mix AS (SELECT node_id, jsonb_object_agg(signal_kind, n) AS mix FROM (SELECT c.node_id, "
        "ms.signal_kind, count(*) AS n FROM conv c JOIN memory_signals ms ON ms.source = c.source "
        "AND ms.thread_id = c.thread_id WHERE ms.origin = 'session_analysis' AND ms.withdrawn_at IS NULL "
        "AND ms.signal_kind = ANY(:kinds) AND ms.prompt_version = coalesce((SELECT max(cap.prompt_version) "
        "FROM memory_signal_captures cap WHERE cap.source = ms.source AND cap.thread_id = ms.thread_id "
        "AND cap.status = 'complete'), ms.prompt_version) GROUP BY c.node_id, ms.signal_kind) x GROUP BY node_id) "
        "SELECT n.id AS node_id, n.name, n.parent_id, n.status, coalesce(h.conversations, 0) AS conversations, "
        "coalesce(h.users, 0) AS users, coalesce(h.succeeded, 0) AS succeeded, coalesce(h.failures, 0) AS failures, "
        "coalesce(h.behavioral_failures, 0) AS behavioral_failures, coalesce(h.attributed, 0) AS attributed, "
        "coalesce(fm.mix, '{}'::jsonb) AS failure_types, coalesce(sm.mix, '{}'::jsonb) AS signals "
        "FROM session_taxonomy_nodes n LEFT JOIN health h ON h.node_id = n.id "
        "LEFT JOIN failure_mix fm ON fm.node_id = n.id LEFT JOIN signal_mix sm ON sm.node_id = n.id "
        "WHERE n.level = :level AND n.status IN ('active', 'dormant') "
        "ORDER BY coalesce(h.conversations, 0) DESC, n.created_at, n.id"
    )


def _ratio(part: int, whole: int) -> float | None:
    return part / whole if whole else None


def _node_health(row: dict[str, Any]) -> dict[str, Any]:
    conversations = int(row["conversations"])
    failures = int(row["failures"])
    signals = {kind: int(row["signals"].get(kind, 0)) for kind in _HEALTH_SIGNAL_KINDS}
    return {
        "node_id": row["node_id"],
        "name": row["name"],
        "parent_id": row["parent_id"],
        "status": row["status"],
        "conversations": conversations,
        "users": int(row["users"]),
        "succeeded": int(row["succeeded"]),
        "success_rate": _ratio(int(row["succeeded"]), conversations),
        "failures": failures,
        "behavioral_failures": int(row["behavioral_failures"]),
        "behavioral_share": _ratio(int(row["behavioral_failures"]), failures),
        "failure_types": {
            kind: int(n) for kind, n in sorted(row["failure_types"].items(), key=lambda kv: (-kv[1], kv[0]))
        },
        "signals": signals,
        "signals_per_conversation": {kind: _ratio(n, conversations) for kind, n in signals.items()},
        "knowledge_missing": signals[KNOWLEDGE_MISSING_KIND],
        "attributed_conversations": int(row["attributed"]),
        "attributed_share": _ratio(int(row["attributed"]), conversations),
    }


def apply_fit_match(
    conn: Connection,
    *,
    run_id: str,
    fit_mode: str,
    seed_run_id: str | None,
    embedding: tuple[str | None, int | None],
    topics: list[dict[str, Any]],
    policy: MatchPolicy,
    now: datetime,
) -> TaxonomyMatch:
    n = SessionTaxonomyNode
    r = SessionTopicRun
    node_rows = conn.execute(
        select(n.id, n.status, n.centroid, n.absent_cold_refits, r.embedding_model, r.embedding_version)
        .select_from(n.__table__.outerjoin(r.__table__, r.id == n.last_run_id))
        .where(n.level == "topic", n.status.in_(("active", "dormant")))
    ).all()
    carried: dict[int, str] = {}
    if seed_run_id is not None and fit_mode == "warm":
        carried = {
            row.topic_id: row.node_id
            for row in conn.execute(
                select(SessionTopic.topic_id, SessionTopic.node_id).where(
                    SessionTopic.run_id == seed_run_id, SessionTopic.node_id.is_not(None)
                )
            )
        }
    clusters = [
        FitCluster(
            topic_id=t["topic_id"],
            centroid=t["centroid"],
            name=t.get("provisional_name"),
            carried_node_id=carried.get(t["topic_id"]),
        )
        for t in topics
        if not t.get("is_misc")
    ]
    nodes = [
        TopicNode(
            id=row.id,
            status=row.status,
            centroid=row.centroid,
            absent_cold_refits=row.absent_cold_refits,
            comparable=(row.embedding_model, row.embedding_version) == embedding,
        )
        for row in node_rows
    ]
    match = match_fit(clusters, nodes, fit_mode=fit_mode, policy=policy)

    if match.new_nodes:
        conn.execute(
            pg_insert(n.__table__),
            [
                {
                    "id": node.id,
                    "level": "topic",
                    "name": node.name,
                    "status": "active",
                    "centroid": node.centroid,
                    "created_at": now,
                    "updated_at": now,
                    "first_run_id": run_id,
                    "last_run_id": run_id,
                }
                for node in match.new_nodes
            ],
        )
    for node_id, change in match.updates.items():
        values: dict[str, Any] = {
            "status": change.status,
            "absent_cold_refits": change.absent_cold_refits,
            "updated_at": now,
        }
        if change.centroid is not None:
            values["centroid"] = change.centroid
            values["last_run_id"] = run_id
        conn.execute(update(n.__table__).where(n.id == node_id).values(**values))
    if match.events:
        conn.execute(
            pg_insert(SessionTaxonomyEvent.__table__),
            [
                {
                    "id": str(uuid.uuid4()),
                    "created_at": now,
                    "kind": event.kind,
                    "node_id": event.node_id,
                    "related_node_id": event.related_node_id,
                    "run_id": run_id,
                    "before": event.before,
                    "after": event.after,
                }
                for event in match.events
            ],
        )
    return match


def _drifted(centroid: list[float] | None, named: list[float] | None, below: float) -> bool:
    if not centroid or not named:
        return False
    return cosine_matrix([centroid], [named])[0][0] < below


class SessionTaxonomyPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def nodes(self, *, level: str | None = None, statuses: tuple[str, ...] | None = None) -> list[dict[str, Any]]:
        n = SessionTaxonomyNode
        stmt = select(n).order_by(n.level, n.created_at, n.id)
        if level is not None:
            stmt = stmt.where(n.level == level)
        if statuses is not None:
            stmt = stmt.where(n.status.in_(statuses))
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]

    def events(self, *, since: datetime | None = None, limit: int = 500) -> list[dict[str, Any]]:
        e = SessionTaxonomyEvent
        stmt = select(e).order_by(e.created_at.desc(), e.id).limit(limit)
        if since is not None:
            stmt = stmt.where(e.created_at >= since)
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]

    def conversation_paths(self, *, placement: str | None = None, limit: int = 1000) -> list[dict[str, Any]]:
        sql = "SELECT * FROM session_conversation_paths"
        params: dict[str, Any] = {"limit": limit}
        if placement is not None:
            sql += " WHERE placement = :placement"
            params["placement"] = placement
        sql += " ORDER BY source, thread_id LIMIT :limit"
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(sa.text(sql), params).mappings()]

    def placement_counts(self) -> dict[str, int]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT placement, count(*) AS n FROM session_conversation_paths GROUP BY placement")
            ).all()
        counts: dict[str, int] = dict.fromkeys(PLACEMENTS, 0)
        counts.update({row.placement: int(row.n) for row in rows})
        return counts

    def node_health(self, *, level: str, since: datetime, until: datetime) -> list[dict[str, Any]]:
        path_column = HEALTH_LEVELS[level]
        params = {"level": level, "since": since, "until": until, "kinds": list(_HEALTH_SIGNAL_KINDS)}
        with self._engine.connect() as conn:
            rows = conn.execute(_health_sql(path_column), params).mappings().all()
        return [_node_health(dict(row)) for row in rows]

    def run_topics(self, run_id: str) -> list[dict[str, Any]]:
        n = SessionTaxonomyNode
        t = SessionTopic
        stmt = (
            select(
                t.topic_id,
                t.size,
                t.provisional_name,
                n.id.label("node_id"),
                n.name,
                n.description,
                n.parent_id,
                n.centroid,
                n.named_centroid,
                n.named_at,
                n.name_pinned,
            )
            .select_from(t.__table__.join(n.__table__, n.id == t.node_id))
            .where(t.run_id == run_id, t.is_misc.is_(False), n.level == "topic", n.status == "active")
            .order_by(t.size.desc(), t.topic_id)
        )
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]

    def naming_queue(self, run_id: str, *, rename_check_below: float, placing: bool = True) -> list[dict[str, Any]]:
        queue = []
        for row in self.run_topics(run_id):
            if row["name_pinned"]:
                continue
            if row["named_at"] is None:
                queue.append({**row, "drifted": False})
            elif (placing and row["parent_id"] is None) or _drifted(
                row["centroid"], row["named_centroid"], rename_check_below
            ):
                queue.append({**row, "drifted": True})
        return queue

    def taxonomy_view(self, run_id: str) -> TaxonomyView:
        n = SessionTaxonomyNode
        with self._engine.connect() as conn:
            groups = conn.execute(
                select(n.id, n.level, n.name, n.description, n.parent_id)
                .where(n.level.in_(("theme", "category")), n.status == "active")
                .order_by(n.created_at, n.id)
            ).all()
        topics = self.run_topics(run_id)
        sizes: dict[str, int] = {}
        names: dict[str, list[str]] = {}
        for topic in topics:
            if topic["parent_id"] is None:
                continue
            sizes[topic["parent_id"]] = sizes.get(topic["parent_id"], 0) + int(topic["size"] or 0)
            if topic["name"] and len(names.setdefault(topic["parent_id"], [])) < TOPIC_NAMES_PER_CATEGORY:
                names[topic["parent_id"]].append(topic["name"])
        themes = tuple(
            ViewTheme(row.id, row.name or "", row.description or "") for row in groups if row.level == "theme"
        )
        categories = tuple(
            ViewCategory(
                row.id,
                row.name or "",
                row.description or "",
                row.parent_id,
                sizes.get(row.id, 0),
                tuple(names.get(row.id, ())),
            )
            for row in groups
            if row.level == "category"
        )
        return TaxonomyView(themes=themes, categories=categories)

    def apply_naming(
        self,
        *,
        run_id: str,
        now: datetime,
        new_nodes: list[dict[str, Any]],
        updates: list[tuple[str, dict[str, Any]]],
        events: list[dict[str, Any]],
    ) -> bool:
        n = SessionTaxonomyNode
        r = SessionTopicRun
        with self._engine.begin() as conn:
            status = conn.execute(select(r.status).where(r.id == run_id).with_for_update(read=True)).scalar()
            if status != "active":
                return False
            if new_nodes:
                conn.execute(
                    pg_insert(n.__table__),
                    [
                        {
                            "status": "active",
                            "created_at": now,
                            "updated_at": now,
                            "named_at": now,
                            "first_run_id": run_id,
                            "last_run_id": run_id,
                            **node,
                        }
                        for node in new_nodes
                    ],
                )
            for node_id, values in updates:
                conn.execute(
                    update(n.__table__)
                    .where(n.id == node_id, n.name_pinned.is_(False), n.last_run_id == run_id)
                    .values(updated_at=now, **values)
                )
            if events:
                conn.execute(
                    pg_insert(SessionTaxonomyEvent.__table__),
                    [
                        {"id": str(uuid.uuid4()), "created_at": now, "run_id": run_id, "actor_user_id": None, **event}
                        for event in events
                    ],
                )
        return True
