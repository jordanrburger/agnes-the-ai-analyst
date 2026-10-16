from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy import Connection, Engine, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.models.session_taxonomy import SessionTaxonomyEvent, SessionTaxonomyNode
from src.models.session_topics import SessionTopic, SessionTopicRun
from src.session_analysis.taxonomy import FitCluster, MatchPolicy, TaxonomyMatch, TopicNode, match_fit

PLACEMENTS = ("placed", "unplaced", "probe")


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
