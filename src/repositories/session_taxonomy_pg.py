from __future__ import annotations

import time
import uuid
from datetime import datetime
from typing import Any, Literal

import sqlalchemy as sa
from sqlalchemy import Connection, Engine, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.agent_runs import UNATTENDED_TRIGGER_KINDS
from src.brain_testing.visibility import inline_visible_sql, visible_sql, with_run
from src.db_transient import is_transient_db_error
from src.models.session_taxonomy import SessionTaxonomyEvent, SessionTaxonomyNode
from src.models.session_topics import SessionTopic, SessionTopicRun
from src.repositories.memory_signals_pg import KNOWLEDGE_MISSING_KIND
from src.session_analysis.fit import cosine_matrix
from src.session_analysis.naming import (
    TOPIC_NAMES_PER_CATEGORY,
    TaxonomyView,
    ViewCategory,
    ViewTheme,
    clean_description,
)
from src.session_analysis.signals import ORGANISATION_KINDS
from src.session_analysis.taxonomy import FitCluster, MatchPolicy, TaxonomyMatch, TopicNode, match_fit
from src.session_telemetry.clients import STORED_CLIENTS

PLACEMENTS = ("placed", "unplaced", "probe")
_REBUILD_ATTEMPTS = 5
LIVE_STATUSES = ("active", "dormant")
PARENT_LEVEL = {"topic": "category", "category": "theme"}
_VECTOR_COLUMNS = ("centroid", "named_centroid")


class TaxonomyEditRefused(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail
HEALTH_LEVELS = {"topic": "topic_id", "category": "category_id", "theme": "theme_id"}


def current_signal_sql() -> str:
    return (
        "ms.origin = 'session_analysis' AND ms.withdrawn_at IS NULL AND ms.prompt_version = coalesce(("
        "SELECT max(cap.prompt_version) FROM memory_signal_captures cap "
        f"WHERE {inline_visible_sql('cap')} AND cap.source = ms.source "
        "AND cap.thread_id = ms.thread_id AND cap.status = 'complete'), ms.prompt_version)"
    )


_HEALTH_SIGNAL_KINDS = tuple(sorted(ORGANISATION_KINDS))
_STORED = ", ".join(f"'{client}'" for client in STORED_CLIENTS)


_EFFECTIVE_SQL = (
    "CASE WHEN sc.owner_restricted AND coalesce(sc.override_decision, sc.decision) = 'normal' THEN 'restrict' "
    "ELSE coalesce(sc.override_decision, sc.decision) END"
)


_CHECKED_SQL = "sc.rated_at IS NOT NULL AND sc.content_seen_at IS NOT NULL AND sc.error_mark IS NOT TRUE"


def _sensitivity_gate_active() -> bool:
    from app.instance_config import get_session_sensitivity_config

    return get_session_sensitivity_config() is not None


def not_held_sql(alias: str) -> str:
    if not _sensitivity_gate_active():
        return "TRUE"
    cleared = (
        f"SELECT 1 FROM session_classification sc WHERE sc.source = {alias}.source AND sc.thread_id = {alias}.thread_id"
    )
    channel = (
        f"({alias}.source = 'chat' AND EXISTS (SELECT 1 FROM chat_sessions ch WHERE ch.id = {alias}.thread_id "
        "AND ch.channel_thread_id IS NOT NULL))"
    )
    return (
        f"({alias}.source NOT IN ('analyst', 'chat') OR {channel} "
        f"OR EXISTS ({cleared} AND {_EFFECTIVE_SQL} = 'normal' AND {_CHECKED_SQL}))"
    )


def not_private_sql(alias: str) -> str:
    return not_held_sql(alias) + " AND " + not_private_only_sql(alias)


def session_content_visible_sql(alias: str) -> str:
    if not _sensitivity_gate_active():
        return "TRUE"
    return f"({alias}.source IS NULL OR {not_held_sql(alias)})"


def not_private_only_sql(alias: str) -> str:
    return (
        f"NOT EXISTS (SELECT 1 FROM chat_sessions cs WHERE {alias}.source = 'chat' AND cs.id = {alias}.thread_id "
        "AND cs.private_since IS NOT NULL) AND NOT EXISTS (SELECT 1 FROM private_client_sessions pc "
        f"WHERE {alias}.source = 'analyst' AND pc.client_session_id = {alias}.thread_id AND CASE WHEN "
        f"(SELECT pf.user_id FROM session_facets pf WHERE {inline_visible_sql('pf')} AND pf.source = 'analyst' "
        f"AND pf.thread_id = {alias}.thread_id) "
        "IS NOT NULL THEN pc.user_id = (SELECT pf.user_id FROM session_facets pf "
        f"WHERE {inline_visible_sql('pf')} AND pf.source = 'analyst' "
        f"AND pf.thread_id = {alias}.thread_id) "
        f"WHEN EXISTS (SELECT 1 FROM client_sessions ps WHERE ps.client IN ({_STORED}) "
        f"AND ps.client_session_id = {alias}.thread_id AND ps.owner_user_id IS NOT NULL) "
        "THEN pc.user_id IN (SELECT ps.owner_user_id FROM client_sessions ps "
        f"WHERE ps.client IN ({_STORED}) AND ps.client_session_id = {alias}.thread_id) "
        "ELSE true END)"
    )


def started_by_sql(facet: str) -> str:
    unattended = ", ".join(f"'{kind}'" for kind in sorted(UNATTENDED_TRIGGER_KINDS))
    return (
        f"CASE WHEN {facet}.source <> 'chat' THEN 'person' ELSE coalesce("
        "(SELECT CASE WHEN bool_or(r.trigger_kind IN ('chat', 'manual')) THEN 'person' "
        f"WHEN bool_or(r.trigger_kind IN ({unattended})) THEN 'automated' "
        "WHEN bool_or(r.trigger_kind = 'api') THEN 'api' END "
        f"FROM agent_runs r WHERE r.session_id = {facet}.thread_id), "
        f"(SELECT 'automated' FROM chat_sessions s WHERE s.id = {facet}.thread_id "
        "AND s.delegated_from IS NOT NULL), 'person') END"
    )


def interactive_sql(facet: str) -> str:
    return f"({started_by_sql(facet)} = 'person' AND coalesce({facet}.turn_count, 1) > 0)"


WindowOn = Literal["conversation_end", "conversation_start"]


def _window_conversations(window_on: WindowOn = "conversation_end") -> str:
    return (
        "SELECT f.source, f.thread_id, f.user_id, f.task_succeeded, f.is_technical_failure, f.turn_count, "
        "f.conversation_start, "
        "nullif(btrim(f.failure_type), '') AS failure_type, p.run_id, p.cluster_id, p.topic_id, p.category_id, "
        "p.theme_id, "
        f"EXISTS (SELECT 1 FROM memory_item_usage u WHERE {visible_sql('u')} AND u.source = f.source "
        "AND u.thread_id = f.thread_id) "
        "AS attributed FROM session_conversation_paths p "
        "JOIN session_facets f ON f.source = p.source AND f.thread_id = p.thread_id "
        f"WHERE {visible_sql('f')} AND f.is_probe IS FALSE AND f.correct_refusal IS NOT TRUE "
        f"AND f.{window_on} >= :since AND f.{window_on} < :until "
        f"AND {not_private_sql('f')}"
    )


def _conversation_outcomes_sql(window_on: WindowOn) -> sa.TextClause:
    return sa.text(
        "SELECT c.source, c.thread_id, c.task_succeeded, c.attributed, c.cluster_id, "
        "coalesce(t.is_misc, false) AS cluster_is_misc, c.topic_id, c.category_id, c.theme_id, "
        f"{interactive_sql('c')} AS interactive "
        f"FROM ({_window_conversations(window_on)}) c "
        "LEFT JOIN session_topics t ON t.run_id = c.run_id AND t.topic_id = c.cluster_id "
        "ORDER BY c.source, c.thread_id"
    )


def _health_ctes(node_column: str, scope: str, window_on: WindowOn) -> str:
    return (
        "WITH conv AS (SELECT source, thread_id, user_id, task_succeeded, is_technical_failure, failure_type, "
        f"{node_column} AS node_id, attributed FROM ({_window_conversations(window_on)}) w WHERE {scope}), "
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
        f"AND ms.thread_id = c.thread_id WHERE {visible_sql('ms')} AND {current_signal_sql()} "
        "AND ms.signal_kind = ANY(:kinds) GROUP BY c.node_id, ms.signal_kind) x GROUP BY node_id) "
    )


_HEALTH_COLUMNS = (
    "coalesce(h.conversations, 0) AS conversations, "
    "coalesce(h.users, 0) AS users, coalesce(h.succeeded, 0) AS succeeded, coalesce(h.failures, 0) AS failures, "
    "coalesce(h.behavioral_failures, 0) AS behavioral_failures, coalesce(h.attributed, 0) AS attributed, "
    "coalesce(fm.mix, '{}'::jsonb) AS failure_types, coalesce(sm.mix, '{}'::jsonb) AS signals "
)


def _health_sql(path_column: str, window_on: WindowOn) -> sa.TextClause:
    return sa.text(
        _health_ctes(path_column, f"{path_column} IS NOT NULL", window_on)
        + "SELECT n.id AS node_id, n.name, n.parent_id, n.status, "
        + _HEALTH_COLUMNS
        + "FROM session_taxonomy_nodes n LEFT JOIN health h ON h.node_id = n.id "
        "LEFT JOIN failure_mix fm ON fm.node_id = n.id LEFT JOIN signal_mix sm ON sm.node_id = n.id "
        "WHERE n.level = :level AND n.status IN ('active', 'dormant') "
        "ORDER BY coalesce(h.conversations, 0) DESC, n.created_at, n.id"
    )


def _unplaced_health_sql(window_on: WindowOn) -> sa.TextClause:
    return sa.text(
        _health_ctes("CAST(NULL AS TEXT)", "topic_id IS NOT NULL AND category_id IS NULL", window_on)
        + "SELECT "
        + _HEALTH_COLUMNS
        + "FROM (SELECT 1) one LEFT JOIN health h ON TRUE LEFT JOIN failure_mix fm ON TRUE "
        "LEFT JOIN signal_mix sm ON TRUE"
    )


def _weekly_trend_sql(path_column: str) -> sa.TextClause:
    return sa.text(
        f"SELECT w.{path_column} AS node_id, "
        "CAST(floor(extract(epoch FROM (w.conversation_start - CAST(:since AS timestamptz))) / 604800) AS integer) "
        "AS bucket, count(*) AS conversations, count(*) FILTER (WHERE w.task_succeeded) AS succeeded "
        f"FROM ({_window_conversations('conversation_start')}) w WHERE w.{path_column} IS NOT NULL "
        "GROUP BY 1, 2"
    )


def _ratio(part: int, whole: int) -> float | None:
    return part / whole if whole else None


def _node_health(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "node_id": row["node_id"],
        "name": row["name"],
        "parent_id": row["parent_id"],
        "status": row["status"],
        **_health_metrics(row),
    }


def _health_metrics(row: dict[str, Any]) -> dict[str, Any]:
    conversations = int(row["conversations"])
    failures = int(row["failures"])
    signals = {kind: int(row["signals"].get(kind, 0)) for kind in _HEALTH_SIGNAL_KINDS}
    return {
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

    def events(
        self,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
        kinds: tuple[str, ...] | None = None,
        node_id: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        e = SessionTaxonomyEvent
        stmt = select(e).order_by(e.created_at.desc(), e.id).limit(limit)
        if since is not None:
            stmt = stmt.where(e.created_at >= since)
        if until is not None:
            stmt = stmt.where(e.created_at < until)
        if kinds:
            stmt = stmt.where(e.kind.in_(kinds))
        if node_id is not None:
            stmt = stmt.where(sa.or_(e.node_id == node_id, e.related_node_id == node_id))
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]

    def tree(self) -> dict[str, Any]:
        n = SessionTaxonomyNode
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(*_public_columns()).where(n.status.in_(LIVE_STATUSES)).order_by(n.level, n.name, n.id)
            ).mappings()
            nodes = [dict(r) for r in rows]
            counts = _conversation_counts(conn)
        for node in nodes:
            node["conversations"] = counts.get(node["id"], 0)
        return {"nodes": nodes, "placement": self.category_placement_counts()}

    def category_placement_counts(self) -> dict[str, int]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT CASE WHEN placement = 'probe' THEN 'probe' "
                    "WHEN category_id IS NOT NULL THEN 'placed' ELSE 'unplaced' END AS bucket, count(*) AS n "
                    f"FROM session_conversation_paths p WHERE {not_private_sql('p')} GROUP BY 1"
                )
            ).all()
        counts: dict[str, int] = dict.fromkeys(PLACEMENTS, 0)
        counts.update({row.bucket: int(row.n) for row in rows})
        return counts

    def node(self, node_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = _public_node(conn, node_id)
            if row is None:
                return None
            counts = _conversation_counts(conn)
            row["conversations"] = counts.get(node_id, 0)
            path = []
            parent_id = row["parent_id"]
            while parent_id is not None and len(path) < 2:
                parent = _public_node(conn, parent_id)
                if parent is None:
                    break
                parent["conversations"] = counts.get(parent["id"], 0)
                path.insert(0, parent)
                parent_id = parent["parent_id"]
            n = SessionTaxonomyNode
            children = [
                {**dict(r), "conversations": counts.get(r["id"], 0)}
                for r in conn.execute(
                    select(*_public_columns())
                    .where(n.parent_id == node_id, n.status.in_(LIVE_STATUSES))
                    .order_by(n.name, n.id)
                ).mappings()
            ]
        return {"node": row, "path": path, "children": children}

    def node_conversations(self, node_id: str, *, limit: int) -> tuple[list[dict[str, Any]], int]:
        column = {"topic": "topic_id", "category": "category_id", "theme": "theme_id"}
        with self._engine.connect() as conn:
            level = conn.execute(select(SessionTaxonomyNode.level).where(SessionTaxonomyNode.id == node_id)).scalar()
            if level not in column:
                return [], 0
            where = f"p.{column[level]} = :node_id"
            where = f"{where} AND {not_private_sql('p')}"
            total = conn.execute(
                sa.text(f"SELECT count(*) FROM session_conversation_paths p WHERE {where}"), {"node_id": node_id}
            ).scalar()
            rows = conn.execute(
                sa.text(
                    "SELECT p.source, p.thread_id, a.distance, f.task_label, f.task_summary, f.task_succeeded, "
                    "f.conversation_start FROM session_conversation_paths p "
                    "JOIN session_facets f ON f.source = p.source AND f.thread_id = p.thread_id "
                    "LEFT JOIN session_topic_assignments a "
                    "ON a.run_id = p.run_id AND a.source = p.source AND a.thread_id = p.thread_id "
                    f"WHERE {visible_sql('f')} AND {where} ORDER BY a.distance ASC NULLS LAST, p.thread_id LIMIT :limit"
                ),
                with_run({"node_id": node_id, "limit": limit}),
            ).mappings()
            return [dict(r) for r in rows], int(total or 0)

    def rename(
        self, node_id: str, *, name: str, description: str | None, actor_user_id: str, now: datetime
    ) -> bool:
        with self._engine.begin() as conn:
            node = _live_for_update(conn, node_id)
            values: dict[str, Any] = {"name": name, "name_pinned": True, "named_at": now, "updated_at": now}
            if description is not None:
                values["description"] = description
            if node["level"] == "topic" and node["centroid"]:
                values["named_centroid"] = node["centroid"]
            before = {"name": node["name"], "description": node["description"], "name_pinned": node["name_pinned"]}
            after = {
                "name": name,
                "description": description if description is not None else node["description"],
                "name_pinned": True,
            }
            if before == after:
                return False
            _update(conn, node_id, values)
            _record(conn, now, actor_user_id, [{"kind": "renamed", "node_id": node_id, "before": before, "after": after}])
            return True

    def move(self, node_id: str, *, parent_id: str, actor_user_id: str, now: datetime) -> bool:
        with self._engine.begin() as conn:
            node = _live_for_update(conn, node_id)
            wanted = PARENT_LEVEL.get(node["level"])
            if wanted is None:
                raise TaxonomyEditRefused("invalid", "a Conversation Theme has no parent to move under")
            parent = _for_update(conn, parent_id)
            if parent["level"] != wanted:
                raise TaxonomyEditRefused("invalid", f"a {node['level']} moves under a {wanted}, not a {parent['level']}")
            if parent["status"] != "active":
                raise TaxonomyEditRefused("conflict", f"the target {wanted} is {parent['status']}")
            if node["parent_id"] == parent_id:
                return False
            _update(conn, node_id, {"parent_id": parent_id, "updated_at": now})
            _record(conn, now, actor_user_id, [_moved_event(node_id, node["parent_id"], parent_id)])
            return True

    def merge(self, node_id: str, *, into_id: str, actor_user_id: str, now: datetime) -> bool:
        if node_id == into_id:
            raise TaxonomyEditRefused("invalid", "a node cannot be merged into itself")
        n = SessionTaxonomyNode
        with self._engine.begin() as conn:
            first, second = sorted((node_id, into_id))
            locked = {first: _for_update(conn, first), second: _for_update(conn, second)}
            node, survivor = locked[node_id], locked[into_id]
            for row in (node, survivor):
                if row["status"] not in LIVE_STATUSES:
                    raise TaxonomyEditRefused("conflict", f"node {row['id']} is {row['status']}")
            if node["level"] != survivor["level"]:
                raise TaxonomyEditRefused("invalid", "only two nodes at the same level can be merged")
            children = conn.execute(
                select(n.id).where(n.parent_id == node_id, n.status.in_(LIVE_STATUSES)).order_by(n.id)
            ).scalars().all()
            if children:
                conn.execute(update(n.__table__).where(n.id.in_(children)).values(parent_id=into_id, updated_at=now))
            conn.execute(
                update(n.__table__).where(n.merged_into_id == node_id).values(merged_into_id=into_id, updated_at=now)
            )
            _update(conn, node_id, {"status": "merged", "merged_into_id": into_id, "updated_at": now})
            events = [_moved_event(child, node_id, into_id) for child in children]
            events.append(
                {
                    "kind": "merged",
                    "node_id": node_id,
                    "related_node_id": into_id,
                    "before": {"status": node["status"]},
                    "after": {"status": "merged", "merged_into_id": into_id, "children_moved": len(children)},
                }
            )
            _record(conn, now, actor_user_id, events)
            return True

    def retire(self, node_id: str, *, actor_user_id: str, now: datetime) -> bool:
        n = SessionTaxonomyNode
        with self._engine.begin() as conn:
            node = _live_for_update(conn, node_id)
            children = conn.execute(
                select(n.id).where(n.parent_id == node_id, n.status.in_(LIVE_STATUSES)).order_by(n.id)
            ).scalars().all()
            if children:
                conn.execute(update(n.__table__).where(n.id.in_(children)).values(parent_id=None, updated_at=now))
            _update(conn, node_id, {"status": "retired", "updated_at": now})
            events = [_moved_event(child, node_id, None) for child in children]
            events.append(
                {
                    "kind": "retired",
                    "node_id": node_id,
                    "before": {"status": node["status"]},
                    "after": {"status": "retired", "children_unparented": len(children)},
                }
            )
            _record(conn, now, actor_user_id, events)
            return True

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
                sa.text(
                    "SELECT placement, count(*) AS n FROM session_conversation_paths p "
                    f"WHERE {not_private_sql('p')} GROUP BY placement"
                )
            ).all()
        counts: dict[str, int] = dict.fromkeys(PLACEMENTS, 0)
        counts.update({row.placement: int(row.n) for row in rows})
        return counts

    def node_health(
        self, *, level: str, since: datetime, until: datetime, window_on: WindowOn = "conversation_end"
    ) -> list[dict[str, Any]]:
        path_column = HEALTH_LEVELS[level]
        params = {"level": level, "since": since, "until": until, "kinds": list(_HEALTH_SIGNAL_KINDS)}
        with self._engine.connect() as conn:
            rows = conn.execute(_health_sql(path_column, window_on), with_run(params)).mappings().all()
        return [_node_health(dict(row)) for row in rows]

    def node_weekly_trend(self, *, level: str, since: datetime, until: datetime) -> dict[str, dict[int, dict[str, int]]]:
        path_column = HEALTH_LEVELS[level]
        trends: dict[str, dict[int, dict[str, int]]] = {}
        with self._engine.connect() as conn:
            rows = conn.execute(_weekly_trend_sql(path_column), with_run({"since": since, "until": until})).mappings()
            for row in rows:
                trends.setdefault(row["node_id"], {})[int(row["bucket"])] = {
                    "conversations": int(row["conversations"]),
                    "succeeded": int(row["succeeded"]),
                }
        return trends

    def unplaced_health(
        self, *, since: datetime, until: datetime, window_on: WindowOn = "conversation_end"
    ) -> dict[str, Any]:
        params = {"since": since, "until": until, "kinds": list(_HEALTH_SIGNAL_KINDS)}
        with self._engine.connect() as conn:
            row = conn.execute(_unplaced_health_sql(window_on), with_run(params)).mappings().one()
        return _health_metrics(dict(row))

    def conversation_outcomes(
        self, *, since: datetime, until: datetime, window_on: WindowOn = "conversation_end"
    ) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(_conversation_outcomes_sql(window_on), with_run({"since": since, "until": until}))
                .mappings()
                .all()
            )
        return [dict(row) for row in rows]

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
            elif (
                (placing and row["parent_id"] is None)
                or not clean_description(row["description"])
                or _drifted(row["centroid"], row["named_centroid"], rename_check_below)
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
        with self._engine.begin() as conn:
            if not _run_is_active(conn, run_id):
                return False
            wanted = [node_id for node_id, _ in updates]
            allowed = set(
                conn.execute(
                    select(n.id)
                    .where(n.id.in_(wanted), n.name_pinned.is_(False), n.last_run_id == run_id)
                    .order_by(n.id)
                    .with_for_update()
                ).scalars()
            )
            if wanted and not allowed:
                return True
            _insert_nodes(conn, run_id, now, new_nodes)
            for node_id, values in updates:
                if node_id in allowed:
                    conn.execute(update(n.__table__).where(n.id == node_id).values(updated_at=now, **values))
            refused = set(wanted) - allowed
            _record(conn, now, None, [e for e in events if e["node_id"] not in refused], run_id=run_id)
        return True

    def repair_descriptions(self, *, run_id: str, now: datetime, repairs: list[dict[str, Any]]) -> int:
        n = SessionTaxonomyNode
        events = []
        with self._engine.begin() as conn:
            if not _run_is_active(conn, run_id):
                return 0
            for repair in repairs:
                changed = conn.execute(
                    update(n.__table__)
                    .where(
                        n.id == repair["id"],
                        n.status.in_(LIVE_STATUSES),
                        n.name_pinned.is_(False),
                        n.description == repair["before"],
                    )
                    .values(description=repair["after"], updated_at=now)
                ).rowcount
                if changed:
                    events.append(
                        {
                            "kind": "description_changed",
                            "node_id": repair["id"],
                            "before": {"description": repair["before"]},
                            "after": {"description": repair["after"], "reason": "description_repaired"},
                        }
                    )
            _record(conn, now, None, events, run_id=run_id)
        return len(events)

    def apply_rebuild(
        self,
        *,
        run_id: str,
        now: datetime,
        actor_user_id: str | None,
        new_nodes: list[dict[str, Any]],
        created_events: list[dict[str, Any]],
        moves: list[tuple[str, str | None, str]],
        retirements: list[str],
    ) -> dict[str, int] | None:
        for attempt in range(1, _REBUILD_ATTEMPTS + 1):
            try:
                return self._apply_rebuild_once(
                    run_id=run_id,
                    now=now,
                    actor_user_id=actor_user_id,
                    new_nodes=new_nodes,
                    created_events=created_events,
                    moves=moves,
                    retirements=retirements,
                )
            except Exception as exc:
                if attempt >= _REBUILD_ATTEMPTS or not is_transient_db_error(exc):
                    raise
                time.sleep(min(0.02 * 2 ** (attempt - 1), 0.2))
        return None

    def _apply_rebuild_once(
        self,
        *,
        run_id: str,
        now: datetime,
        actor_user_id: str | None,
        new_nodes: list[dict[str, Any]],
        created_events: list[dict[str, Any]],
        moves: list[tuple[str, str | None, str]],
        retirements: list[str],
    ) -> dict[str, int] | None:
        n = SessionTaxonomyNode
        new_ids = {row["id"] for row in new_nodes}
        touched = (
            {node_id for move in moves for node_id in move if node_id is not None}
            | set(retirements)
            | {row["parent_id"] for row in new_nodes if row.get("parent_id")}
        ) - new_ids
        with self._engine.begin() as conn:
            live = {
                row.id
                for row in conn.execute(
                    select(n.id, n.status).where(n.id.in_(sorted(touched))).order_by(n.id).with_for_update()
                )
                if row.status in LIVE_STATUSES
            }
            if not _run_is_active(conn, run_id):
                return None
            usable = live | new_ids
            _insert_nodes(conn, run_id, now, [_with_usable_parent(row, usable) for row in new_nodes])
            counts = {"moved": 0, "retired_categories": 0, "retired_themes": 0}
            events: list[dict[str, Any]] = []
            for node_id, before, after in moves:
                if after not in usable:
                    continue
                moved = conn.execute(
                    update(n.__table__)
                    .where(
                        n.id == node_id,
                        n.status.in_(LIVE_STATUSES),
                        n.name_pinned.is_(False),
                        n.parent_id.is_not_distinct_from(before),
                    )
                    .values(parent_id=after, updated_at=now)
                ).rowcount
                if moved:
                    counts["moved"] += 1
                    events.append(_moved_event(node_id, before, after))
            kept_new: set[str] = set()
            for row in sorted(new_nodes, key=lambda r: r["level"] != "category"):
                if _has_live_children(conn, row["id"]):
                    kept_new.add(row["id"])
                else:
                    conn.execute(sa.delete(n.__table__).where(n.id == row["id"]))
            for node_id in retirements:
                if _has_live_children(conn, node_id):
                    continue
                retired = conn.execute(
                    update(n.__table__)
                    .where(n.id == node_id, n.status.in_(LIVE_STATUSES), n.name_pinned.is_(False))
                    .values(status="retired", updated_at=now)
                    .returning(n.level)
                ).scalar()
                if retired is not None:
                    counts["retired_categories" if retired == "category" else "retired_themes"] += 1
                    events.append(
                        {
                            "kind": "retired",
                            "node_id": node_id,
                            "before": {"status": "active"},
                            "after": {"status": "retired"},
                        }
                    )
            created = [e for e in created_events if e["node_id"] in kept_new]
            counts["new_categories"] = sum(1 for r in new_nodes if r["id"] in kept_new and r["level"] == "category")
            counts["new_themes"] = sum(1 for r in new_nodes if r["id"] in kept_new and r["level"] == "theme")
            _record(conn, now, actor_user_id, created + events, run_id=run_id)
        return counts

def _public_columns() -> list[Any]:
    return [c for c in SessionTaxonomyNode.__table__.columns if c.name not in _VECTOR_COLUMNS]


def _public_node(conn: Connection, node_id: str) -> dict[str, Any] | None:
    row = conn.execute(select(*_public_columns()).where(SessionTaxonomyNode.id == node_id)).mappings().first()
    return dict(row) if row is not None else None


def _conversation_counts(conn: Connection) -> dict[str, int]:
    rows = conn.execute(
        sa.text(
            "SELECT topic_id, category_id, theme_id, count(*) AS n FROM session_conversation_paths p "
            f"WHERE placement = 'placed' AND {not_private_sql('p')} GROUP BY topic_id, category_id, theme_id"
        )
    ).all()
    counts: dict[str, int] = {}
    for row in rows:
        for node_id in (row.topic_id, row.category_id, row.theme_id):
            if node_id is not None:
                counts[node_id] = counts.get(node_id, 0) + int(row.n)
    return counts


def _for_update(conn: Connection, node_id: str) -> dict[str, Any]:
    n = SessionTaxonomyNode
    row = conn.execute(select(n.__table__).where(n.id == node_id).with_for_update()).mappings().first()
    if row is None:
        raise TaxonomyEditRefused("not_found", f"no taxonomy node {node_id}")
    return dict(row)


def _live_for_update(conn: Connection, node_id: str) -> dict[str, Any]:
    node = _for_update(conn, node_id)
    if node["status"] not in LIVE_STATUSES:
        raise TaxonomyEditRefused("conflict", f"node {node_id} is {node['status']}")
    return node


def _update(conn: Connection, node_id: str, values: dict[str, Any]) -> None:
    n = SessionTaxonomyNode
    conn.execute(update(n.__table__).where(n.id == node_id).values(**values))


def _with_usable_parent(row: dict[str, Any], usable: set[str]) -> dict[str, Any]:
    return {**row, "parent_id": row["parent_id"] if row.get("parent_id") in usable else None}


def _has_live_children(conn: Connection, node_id: str) -> bool:
    n = SessionTaxonomyNode
    return (
        conn.execute(select(n.id).where(n.parent_id == node_id, n.status.in_(LIVE_STATUSES)).limit(1)).first()
        is not None
    )


def _moved_event(node_id: str, before: str | None, after: str | None) -> dict[str, Any]:
    return {"kind": "moved", "node_id": node_id, "before": {"parent_id": before}, "after": {"parent_id": after}}


def _run_is_active(conn: Connection, run_id: str) -> bool:
    r = SessionTopicRun
    return conn.execute(select(r.status).where(r.id == run_id).with_for_update(read=True)).scalar() == "active"


def _insert_nodes(conn: Connection, run_id: str, now: datetime, new_nodes: list[dict[str, Any]]) -> None:
    if not new_nodes:
        return
    conn.execute(
        pg_insert(SessionTaxonomyNode.__table__),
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


def _record(
    conn: Connection,
    now: datetime,
    actor_user_id: str | None,
    events: list[dict[str, Any]],
    *,
    run_id: str | None = None,
) -> None:
    if not events:
        return
    conn.execute(
        pg_insert(SessionTaxonomyEvent.__table__),
        [
            {
                "id": str(uuid.uuid4()),
                "created_at": now,
                "run_id": run_id,
                "actor_user_id": actor_user_id,
                "related_node_id": None,
                "before": None,
                "after": None,
                **event,
            }
            for event in events
        ],
    )
