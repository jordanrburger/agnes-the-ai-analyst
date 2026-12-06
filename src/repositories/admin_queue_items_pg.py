from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.brain_testing.visibility import visible_sql, with_run
from src.repositories.agent_place_pg import ORPHAN_PREDICATE, ORPHAN_SOURCE
from src.repositories.cant_answer_reports_pg import SESSION_ANALYSIS_SURFACE
from src.repositories.certification_requests_pg import OPEN_PREDICATE as OPEN_CERTIFICATION_REQUEST
from src.repositories.improvement_proposals_pg import OPEN_STATUSES
from src.repositories.issue_triage_pg import answer_held_sql
from src.repositories.share_requests_pg import COVERED_NOTE


def _actor(column: str) -> str:
    return (
        "(SELECT COALESCE(NULLIF(u.name, ''), u.email) FROM users u "
        f"WHERE u.id = {column} OR u.email = {column} LIMIT 1)"
    )


def _actor_id(column: str) -> str:
    return f"(SELECT u.id FROM users u WHERE u.id = {column} OR u.email = {column} LIMIT 1)"


_OPEN_PROPOSAL_STATUSES = "(" + ", ".join(f"'{status}'" for status in OPEN_STATUSES) + ")"


_DATA_REQUEST_REPORT = "r.destination_kind = 'data_request' AND r.destination_id = p.id"
_DATA_REQUEST_ASKED = (
    f"(SELECT count(*) FILTER (WHERE r.surface <> '{SESSION_ANALYSIS_SURFACE}') > 0 OR count(*) >= 2 OR count(*) = 0 "
    f"FROM cant_answer_reports r WHERE {_DATA_REQUEST_REPORT})"
)


_OWNER_FINDING = (
    "COALESCE(p.payload ->> 'scope', 'all') = 'all' AND COALESCE(p.payload ->> 'admin_only', '') <> 'true'"
)
_FINDING_ROUTED = f"{_OWNER_FINDING} AND COALESCE(p.payload ->> 'metric_id', '') = ANY(CAST(:routed_metric_ids AS text[]))"
_FIX_GAP = (
    "p.target_kind = 'source_gap' AND COALESCE(p.payload ->> 'gap_kind', "
    "CASE WHEN p.payload ->> 'statement_kind' = 'finding' THEN 'fix' ELSE 'knowledge' END) = 'fix'"
)
_ISSUE_LINKED = "i.external_key IS NOT NULL"
_REPORT_ROUTED = "COALESCE(f.metric_id, '') = ANY(CAST(:routed_metric_ids AS text[]))"
_OWNER_ROUTED_QUEUES = frozenset({"semantic_findings", "semantic_reports"})


@dataclass(frozen=True)
class _Queue:
    source: str
    item_id: str
    since: str
    waiting: str
    display: str
    state: str
    gate: str = "TRUE"


def _submission_statuses() -> list[str]:
    from app.web.admin_signals import _SUBMISSION_REVIEW_STATUSES

    return list(_SUBMISSION_REVIEW_STATUSES)


_QUEUES: dict[str, _Queue] = {
    "store_submissions": _Queue(
        source="store_submissions s LEFT JOIN users su ON su.id = s.submitter_id "
        "LEFT JOIN store_entities se ON se.id = s.entity_id",
        item_id="s.id",
        since="COALESCE(s.created_at, 'epoch'::timestamptz)",
        waiting="s.status = ANY(CAST(:statuses AS text[]))",
        display="s.name AS name, NULLIF(se.title, '') AS title, s.version AS version, s.type AS type, "
        "s.status AS status, "
        "COALESCE(NULLIF(su.name, ''), s.submitter_email, su.email) AS submitter",
        state=f"s.status AS state, {_actor('s.override_by')} AS actor, {_actor_id('s.override_by')} AS actor_id, s.reviewed_by_model AS model",
    ),
    "store_verification": _Queue(
        source="store_entities e LEFT JOIN users eu ON eu.id = e.owner_user_id",
        item_id="e.id",
        since="COALESCE(e.updated_at, e.created_at, 'epoch'::timestamptz)",
        waiting="e.verification_state = 'requested'",
        display="e.name AS name, e.title AS title, e.type AS type, "
        "COALESCE(NULLIF(eu.name, ''), eu.email, e.owner_username) AS owner",
        state=f"e.verification_state AS state, {_actor('e.verified_by')} AS actor, {_actor_id('e.verified_by')} AS actor_id",
    ),
    "agent_share_requests": _Queue(
        source="share_requests r "
        "LEFT JOIN agents ag ON r.resource_type = 'agent' AND ag.id = r.resource_id "
        "LEFT JOIN store_entities se ON r.resource_type = 'store_entity' AND se.id = r.resource_id "
        "LEFT JOIN user_groups ug ON ug.id = r.requested_group_id "
        "LEFT JOIN users ru ON ru.id = r.requested_by",
        item_id="r.id",
        since="COALESCE(r.created_at, 'epoch'::timestamptz)",
        waiting="r.status = 'pending' AND ("
        "(r.resource_type = 'agent' "
        "AND EXISTS (SELECT 1 FROM agents wa WHERE wa.id = r.resource_id AND wa.deleted_at IS NULL)) "
        "OR (r.resource_type = 'store_entity' AND EXISTS (SELECT 1 FROM store_entities ws "
        "WHERE ws.id = r.resource_id AND ws.type = 'agent' AND ws.visibility_status <> 'archived')))",
        display="COALESCE(ag.name, NULLIF(se.title, ''), se.name, r.resource_id) AS resource_name, "
        "r.resource_type AS resource_type, ug.name AS group_name, "
        "COALESCE(NULLIF(ru.name, ''), ru.email, r.requested_by) AS requester",
        state=f"CASE WHEN r.status = 'withdrawn' AND r.note = '{COVERED_NOTE}' THEN 'covered' ELSE r.status END AS state, "
        f"{_actor('r.decided_by')} AS actor, {_actor_id('r.decided_by')} AS actor_id",
    ),
    "studio_suggestions": _Queue(
        source="authoring_suggestions a",
        item_id="a.id",
        since="COALESCE(a.created_at, 'epoch'::timestamptz)",
        waiting="a.status = 'pending'",
        display="a.domain AS domain, a.payload ->> 'name' AS payload_name, "
        f"COALESCE({_actor('a.created_by')}, a.created_by) AS created_by",
        state=f"a.status AS state, {_actor('a.resolved_by')} AS actor, {_actor_id('a.resolved_by')} AS actor_id",
    ),
    "issue_reports": _Queue(
        source="issue_reports i LEFT JOIN users iu ON iu.id = i.created_by",
        item_id="i.id",
        since="COALESCE(i.created_at, 'epoch'::timestamptz)",
        waiting=f"i.status <> 'resolved' AND NOT ({_ISSUE_LINKED}) AND NOT {answer_held_sql('i.id')}",
        display="i.number AS number, i.title AS title, i.external_key AS external_key, "
        "COALESCE(NULLIF(iu.name, ''), i.created_by_email, iu.email) AS reporter",
        state=f"CASE WHEN i.status <> 'resolved' AND {_ISSUE_LINKED} THEN 'linked' "
        f"WHEN i.status <> 'resolved' AND {answer_held_sql('i.id')} THEN 'held' ELSE i.status END AS state, "
        f"COALESCE({_actor('i.resolved_by')}, i.external_resolved_by) AS actor, "
        f"{_actor_id('i.resolved_by')} AS actor_id",
    ),
    "semantic_findings": _Queue(
        source="improvement_proposals p",
        item_id="p.id",
        since="COALESCE(p.created_at, 'epoch'::timestamptz)",
        waiting=f"p.target_kind = 'semantic_model' AND p.status IN {_OPEN_PROPOSAL_STATUSES} AND NOT ({_FINDING_ROUTED})",
        display="p.payload ->> 'address' AS address, p.subject AS subject, "
        f"COALESCE({_actor('p.created_by')}, p.created_by) AS finder",
        state=f"p.status AS state, p.policy_decision AS policy, {_actor('p.decided_by')} AS actor, "
        f"{_actor_id('p.decided_by')} AS actor_id, ({_FINDING_ROUTED}) AS routed",
        gate=visible_sql("p"),
    ),
    "semantic_reports": _Queue(
        source="semantic_feedback f",
        item_id="f.id",
        since="COALESCE(f.created_at, 'epoch'::timestamptz)",
        waiting=f"f.kind = 'issue' AND f.status <> 'resolved' AND NOT ({_REPORT_ROUTED})",
        display=f"f.question AS question, COALESCE({_actor('f.created_by')}, f.created_by) AS reporter",
        state=f"f.status AS state, {_actor('f.resolved_by')} AS actor, {_actor_id('f.resolved_by')} AS actor_id, "
        f"({_REPORT_ROUTED}) AS routed",
    ),
    "certification_requests": _Queue(
        source="semantic_feedback",
        item_id="semantic_feedback.id",
        since="COALESCE(semantic_feedback.created_at, 'epoch'::timestamptz)",
        waiting=OPEN_CERTIFICATION_REQUEST,
        display="semantic_feedback.question AS question, "
        "(SELECT count(*) FROM semantic_feedback_votes v WHERE v.feedback_id = semantic_feedback.id) AS votes",
        state="semantic_feedback.status AS state, semantic_feedback.resolution_kind AS resolution, "
        f"{_actor('semantic_feedback.resolved_by')} AS actor, {_actor_id('semantic_feedback.resolved_by')} AS actor_id",
    ),
    "data_requests": _Queue(
        source="improvement_proposals p",
        item_id="p.id",
        since="COALESCE(p.created_at, 'epoch'::timestamptz)",
        waiting=f"p.target_kind = 'data_request' AND p.status IN {_OPEN_PROPOSAL_STATUSES} AND {_DATA_REQUEST_ASKED}",
        display="p.subject AS what, p.support_distinct_users AS people, "
        f"(SELECT count(*) FROM cant_answer_reports r WHERE {_DATA_REQUEST_REPORT} "
        f"AND r.surface = '{SESSION_ANALYSIS_SURFACE}') AS found, "
        f"(SELECT count(DISTINCT r.user_id) FROM cant_answer_reports r WHERE {_DATA_REQUEST_REPORT} "
        f"AND r.surface <> '{SESSION_ANALYSIS_SURFACE}') AS asked, "
        "(SELECT h FROM cant_answer_reports r CROSS JOIN LATERAL jsonb_array_elements(r.sources) h "
        "WHERE r.destination_kind = 'data_request' AND r.destination_id = p.id AND h ->> 'kind' = 'user_hint' "
        "ORDER BY r.created_at, r.id LIMIT 1) AS source_hint",
        state=f"p.status AS state, {_actor('p.decided_by')} AS actor, {_actor_id('p.decided_by')} AS actor_id",
        gate=visible_sql("p"),
    ),
    "directory_corrections": _Queue(
        source="directory_corrections c",
        item_id="c.id",
        since="c.created_at",
        waiting="c.state = 'open'",
        display=f"c.about_email AS what, c.field AS field, {_actor('c.confirmed_by')} AS confirmed_by",
        state=f"c.state AS state, {_actor('c.decided_by')} AS actor, {_actor_id('c.decided_by')} AS actor_id",
    ),
    "orphaned_agents": _Queue(
        source=ORPHAN_SOURCE,
        item_id="a.id",
        since="u.deactivated_at",
        waiting=ORPHAN_PREDICATE,
        display="a.name AS what, u.email AS owner",
        state=(
            "CASE WHEN a.deleted_at IS NOT NULL THEN 'deleted' "
            f"WHEN u.deactivated_at IS NULL OR ({ORPHAN_PREDICATE}) THEN 'open' ELSE 'not_built' END AS state, "
            "NULL AS actor, NULL AS actor_id"
        ),
    ),
}

QUEUE_KEYS: tuple[str, ...] = tuple(_QUEUES)


class AdminQueueItemsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    @staticmethod
    def _queue(queue_key: str) -> _Queue:
        try:
            return _QUEUES[queue_key]
        except KeyError:
            raise ValueError(f"unknown admin queue: {queue_key}") from None

    @staticmethod
    def _params(queue_key: str, params: dict[str, Any]) -> dict[str, Any]:
        if queue_key == "store_submissions":
            params["statuses"] = _submission_statuses()
        if queue_key in _OWNER_ROUTED_QUEUES:
            from src.semantic.metric_owner_routes import live_owners

            params["routed_metric_ids"] = sorted(live_owners())
        return with_run(params)

    def waiting_ids(self, queue_key: str) -> set[str]:
        q = self._queue(queue_key)
        sql = f"SELECT {q.item_id} FROM {q.source} WHERE {q.gate} AND {q.waiting}"
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), self._params(queue_key, {})).all()
        return {str(r[0]) for r in rows}

    def waiting_count(self, queue_key: str) -> int:
        q = self._queue(queue_key)
        sql = f"SELECT count(*) FROM {q.source} WHERE {q.gate} AND {q.waiting}"
        with self._engine.connect() as conn:
            return int(conn.execute(sa.text(sql), self._params(queue_key, {})).scalar() or 0)

    def waiting_items(
        self,
        queue_key: str,
        *,
        exclude_ids: Sequence[str],
        limit: int,
        only_ids: Sequence[str] | None = None,
    ) -> list[dict[str, Any]]:
        q = self._queue(queue_key)
        only = "" if only_ids is None else f"AND {q.item_id} = ANY(CAST(:only AS text[])) "
        sql = (
            f"SELECT {q.item_id} AS id, {q.since} AS since, {q.display} FROM {q.source} "
            f"WHERE {q.gate} AND {q.waiting} AND NOT ({q.item_id} = ANY(CAST(:exclude AS text[]))) {only}"
            f"ORDER BY {q.since} DESC, {q.item_id} LIMIT :limit"
        )
        extra: dict[str, Any] = {"exclude": list(exclude_ids), "limit": int(limit)}
        if only_ids is not None:
            extra["only"] = list(only_ids)
        params = self._params(queue_key, extra)
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(sa.text(sql), params).mappings().all()]

    def states(self, queue_key: str, item_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
        if not item_ids:
            return {}
        q = self._queue(queue_key)
        sql = (
            f"SELECT {q.item_id} AS id, ({q.waiting}) AS waiting, {q.state} FROM {q.source} "
            f"WHERE {q.gate} AND {q.item_id} = ANY(CAST(:ids AS text[]))"
        )
        params = self._params(queue_key, {"ids": list(item_ids)})
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), params).mappings().all()
        return {str(r["id"]): dict(r) for r in rows}

    def owner_waiting(self, metric_id: str) -> dict[str, list[dict[str, Any]]]:
        findings_sql = (
            "SELECT p.id, p.target_kind, COALESCE(NULLIF(p.payload ->> 'title', ''), p.subject) AS title, "
            "p.payload ->> 'address' AS address, p.payload ->> 'model_id' AS model_id, "
            "COALESCE(p.payload -> 'domain_ids', '[]'::jsonb) AS domain_ids, p.created_at "
            "FROM improvement_proposals p "
            f"WHERE {visible_sql('p')} AND (p.target_kind = 'semantic_model' OR ({_FIX_GAP})) "
            f"AND p.status IN {_OPEN_PROPOSAL_STATUSES} AND {_OWNER_FINDING} "
            "AND p.payload ->> 'metric_id' = :metric_id ORDER BY p.created_at DESC, p.id"
        )
        reports_sql = (
            "SELECT f.id, f.question, f.comment, f.created_at FROM semantic_feedback f "
            "WHERE f.kind = 'issue' AND f.status <> 'resolved' AND f.metric_id = :metric_id "
            "ORDER BY f.created_at DESC, f.id"
        )
        with self._engine.connect() as conn:
            findings = conn.execute(sa.text(findings_sql), with_run({"metric_id": metric_id})).mappings().all()
            reports = conn.execute(sa.text(reports_sql), {"metric_id": metric_id}).mappings().all()
        return {"findings": [dict(r) for r in findings], "reports": [dict(r) for r in reports]}

    def owner_waiting_counts(self, metric_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
        ids = sorted(set(metric_ids))
        if not ids:
            return {}
        sql = (
            "WITH m AS (SELECT unnest(CAST(:ids AS text[])) AS metric_id) "
            "SELECT m.metric_id, "
            "(SELECT COALESCE(NULLIF(d.display_name, ''), d.name) FROM metric_definitions d WHERE d.id = m.metric_id) "
            "AS name, "
            f"(SELECT count(*) FROM improvement_proposals p WHERE {visible_sql('p')} AND p.mirrored_from IS NULL "
            "AND p.target_kind = 'semantic_model' "
            f"AND p.status IN {_OPEN_PROPOSAL_STATUSES} AND {_OWNER_FINDING} "
            "AND p.payload ->> 'metric_id' = m.metric_id) AS findings, "
            f"(SELECT count(*) FROM improvement_proposals p WHERE {visible_sql('p')} AND p.mirrored_from IS NULL "
            f"AND {_FIX_GAP} "
            f"AND p.status IN {_OPEN_PROPOSAL_STATUSES} AND {_OWNER_FINDING} "
            "AND p.payload ->> 'metric_id' = m.metric_id) AS fixes, "
            "(SELECT count(*) FROM semantic_feedback f WHERE f.kind = 'issue' AND f.status <> 'resolved' "
            "AND f.metric_id = m.metric_id) AS reports "
            "FROM m"
        )
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), with_run({"ids": ids})).mappings().all()
        return {
            str(r["metric_id"]): {
                "name": r["name"] or str(r["metric_id"]),
                "findings": int(r["findings"]),
                "fixes": int(r["fixes"]),
                "reports": int(r["reports"]),
            }
            for r in rows
        }

    def routed_fix_gap_count(self, owner_domains: Mapping[str, frozenset[str]]) -> int:
        ids = sorted(owner_domains)
        if not ids:
            return 0
        sql = (
            "SELECT p.payload ->> 'metric_id' AS metric_id, COALESCE(p.payload -> 'domain_ids', '[]'::jsonb) AS domain_ids "
            f"FROM improvement_proposals p WHERE {visible_sql('p')} AND {_FIX_GAP} "
            f"AND p.status IN {_OPEN_PROPOSAL_STATUSES} AND {_OWNER_FINDING} "
            "AND p.payload ->> 'metric_id' = ANY(CAST(:ids AS text[]))"
        )
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), with_run({"ids": ids})).mappings().all()
        return sum(1 for r in rows if set(r["domain_ids"] or []) <= owner_domains[str(r["metric_id"])])
