from __future__ import annotations

import hashlib
import json
import secrets
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection, Engine

from src.instance_mirror.gate import own_clause
from src.brain_testing.visibility import visible, visible_sql, with_run
from src.corporate_memory.scope import ALL, GROUP_SCOPE_SQL, SUGGESTED_SCOPE_KEY, MemoryReader
from src.models.improvement_proposals import ImprovementProposal, ImprovementProposalEvidence
from src.models.memory_checks import MemoryCheckEvaluation
from src.models.memory_signals import MemorySignal
from src.repositories.memory_signals_pg import ITEM_REPORT_SOURCE
from src.repositories.session_taxonomy_pg import not_private_sql, session_content_visible_sql
from src.session_analysis.record import SOURCES as CONVERSATION_SOURCES

TARGET_KIND_MEMORY = "memory"
TARGET_KIND_SOURCE_GAP = "source_gap"
TARGET_KIND_DATA_REQUEST = "data_request"
SOURCE_GAP_SIGNAL = "source_gap"
PROPOSAL_ACTIONS = ("create", "update", "retire", "resolve_conflict")
EVIDENCE_KIND_WITHDRAWAL = "withdrawal"
EVIDENCE_KIND_RECHECK = "recheck"
EVIDENCE_KIND_REVIEWER = "reviewer"
EVIDENCE_KIND_PROMOTION = "promotion"
PROMOTION_WITHDRAWN = "promotion_withdrawn"
SIGNAL_WITHDRAWN = "signal_withdrawn"
DIRECT_SIGNAL_KEY = "direct_signal_id"
EVIDENCE_KINDS = (
    "signal",
    "legacy_item",
    EVIDENCE_KIND_REVIEWER,
    EVIDENCE_KIND_WITHDRAWAL,
    EVIDENCE_KIND_RECHECK,
    EVIDENCE_KIND_PROMOTION,
)
NOT_SUPPORT_KINDS = (EVIDENCE_KIND_WITHDRAWAL, EVIDENCE_KIND_RECHECK)
STATUS_DRAFTED = "drafted"
STATUS_EVALUATING = "evaluating"
STATUS_UNVERIFIED = "unverified"
STATUS_VERIFIED = "verified"
STATUS_REJECTED = "rejected"
STATUS_APPLIED = "applied"
STATUS_OPEN = "open"
STATUS_MERGED = "merged"
MERGED_INTO_KEY = "merged_into"
MERGED_FROM_KEY = "merged_from"
OPEN_STATUSES = (STATUS_DRAFTED, STATUS_EVALUATING, STATUS_UNVERIFIED, STATUS_VERIFIED)
REOPENS_PROPOSAL_KEY = "reopens_proposal_id"
STATEMENT_EDITED_AT_KEY = "statement_edited_at"
NEEDS_PERSON_KEY = "needs_person"
CHECKS_REQUEUED_KEY = "checks_requeued_at"
EVALUATION_VERDICTS = frozenset({STATUS_VERIFIED, STATUS_UNVERIFIED})
CHECK_VERDICT_REASONS = ("no_lift", "regression", "checks_redrafted", "unproven")
CHECKED_TARGET_KINDS = frozenset({TARGET_KIND_MEMORY})
CHECKABLE_TARGET_KINDS = frozenset({TARGET_KIND_MEMORY, "skill"})
_CHUNK = 500
_OPEN_SQL = "('drafted', 'evaluating', 'unverified', 'verified')"
_EDITED_COUNT = (
    "COALESCE(jsonb_array_length(CASE WHEN jsonb_typeof(p.payload -> 'edited_fields') = 'array' "
    "THEN p.payload -> 'edited_fields' END), 0)"
)
_DECIDED_WITHOUT_REVIEWER = "coalesce(p.policy_decision, 'review') <> 'review'"
_JUDGEMENT = sa.text(
    "SELECT e.signal_kind, "
    "COUNT(DISTINCT p.id) FILTER (WHERE p.status = 'applied' AND p.decided_at >= :since "
    f"AND {_EDITED_COUNT} = 0) AS approved_as_is, "
    "COUNT(DISTINCT p.id) FILTER (WHERE p.status = 'applied' AND p.decided_at >= :since "
    f"AND {_EDITED_COUNT} > 0) AS approved_edited, "
    "COUNT(DISTINCT p.id) FILTER (WHERE p.status = 'rejected' AND p.decided_at >= :since) AS rejected, "
    f"COUNT(DISTINCT p.id) FILTER (WHERE p.status IN {_OPEN_SQL} AND p.created_at >= :since) AS open, "
    "COUNT(DISTINCT p.id) FILTER (WHERE p.status = 'applied' AND p.decided_at >= :since "
    f"AND {_EDITED_COUNT} = 0 AND {_DECIDED_WITHOUT_REVIEWER}) AS approved_auto, "
    "COUNT(DISTINCT p.id) FILTER (WHERE p.status = 'rejected' AND p.decided_at >= :since "
    f"AND {_DECIDED_WITHOUT_REVIEWER}) AS rejected_auto "
    "FROM improvement_proposals p JOIN improvement_proposal_evidence e ON e.proposal_id = p.id "
    f"AND {visible_sql('e')} "
    f"WHERE {visible_sql('p')} AND p.target_kind = 'memory' AND e.evidence_kind = 'signal' "
    "AND e.signal_kind IS NOT NULL "
    "GROUP BY e.signal_kind ORDER BY e.signal_kind"
)
NORMALIZED_SQL = "lower(regexp_replace(trim({}), '\\s+', ' ', 'g'))"
_ORGANISATION_SCOPE = "(p.payload->>'scope' = 'all' OR p.payload->>'scope' ~ :group_scope)"
_NO_BACKING_SIGNAL = (
    f"NOT EXISTS (SELECT 1 FROM memory_signals s WHERE {visible_sql('s')} AND s.source = e.source "
    "AND s.thread_id = e.thread_id "
    f"AND s.signal_kind = e.signal_kind AND {NORMALIZED_SQL.format('s.statement')} = "
    f"{NORMALIZED_SQL.format('e.statement')})"
)
_UNBACKED_FILTER = (
    f"p.target_kind = '{TARGET_KIND_MEMORY}' AND p.status IN {_OPEN_SQL} AND {_ORGANISATION_SCOPE} "
    f"AND EXISTS (SELECT 1 FROM improvement_proposal_evidence e WHERE {visible_sql('e')} "
    "AND e.proposal_id = p.id AND e.evidence_kind = 'signal' AND e.withdrawn_at IS NULL "
    f"AND e.kept_reason IS NULL AND {_NO_BACKING_SIGNAL})"
)
_UNBACKED_COUNT = sa.text(
    f"SELECT COUNT(*) FROM improvement_proposals p WHERE {visible_sql('p')} AND {_UNBACKED_FILTER}"
)
_KEPT_BY_QUOTE_COUNT = sa.text(
    "SELECT COUNT(DISTINCT p.id) FROM improvement_proposals p JOIN improvement_proposal_evidence e "
    f"ON e.proposal_id = p.id AND {visible_sql('e')} WHERE {visible_sql('p')} "
    f"AND p.target_kind = '{TARGET_KIND_MEMORY}' AND {_ORGANISATION_SCOPE} "
    f"AND e.evidence_kind = 'signal' AND e.withdrawn_at IS NULL AND e.kept_reason IS NOT NULL AND {_NO_BACKING_SIGNAL}"
)
_UNBACKED_LIST = sa.text(
    f"SELECT p.id, p.subject, p.status FROM improvement_proposals p WHERE {visible_sql('p')} AND {_UNBACKED_FILTER} "
    "ORDER BY p.created_at, p.id LIMIT :limit"
)
_LATEST_CHECK = (
    "(SELECT v.status FROM memory_check_evaluations v WHERE v.proposal_id = p.id AND v.trigger <> 'recheck' "
    "AND v.status IN ('verified', 'unverified') "
    "AND (p.payload->>'statement_edited_at' IS NULL "
    "OR v.started_at > (p.payload->>'statement_edited_at')::timestamptz) ORDER BY v.started_at DESC, v.id DESC LIMIT 1)"
)
_IMPACT = sa.text(
    "SELECT COUNT(*) AS created, "
    f"COUNT(*) FILTER (WHERE p.status IN {_OPEN_SQL}) AS open, "
    "COUNT(*) FILTER (WHERE p.status = 'applied') AS applied, "
    "COUNT(*) FILTER (WHERE p.status IN ('applied', 'rejected')) AS decided, "
    f"COUNT(*) FILTER (WHERE p.status = 'applied' AND {_DECIDED_WITHOUT_REVIEWER}) AS applied_auto, "
    f"COUNT(*) FILTER (WHERE p.status = 'rejected' AND {_DECIDED_WITHOUT_REVIEWER}) AS rejected_auto, "
    f"COUNT(*) FILTER (WHERE {_LATEST_CHECK} = 'verified') AS verified, "
    f"COUNT(*) FILTER (WHERE {_LATEST_CHECK} IS NOT NULL) AS checked "
    "FROM improvement_proposals p "
    f"WHERE {visible_sql('p')} AND p.target_kind = 'memory' AND p.status <> '{STATUS_MERGED}' "
    "AND p.created_at >= :since AND p.created_at < :until "
    f"AND {_ORGANISATION_SCOPE}"
)
_APPLIED_BETWEEN = sa.text(
    "SELECT p.id, p.target_kind, p.action, p.subject, "
    "CASE WHEN p.target_kind = 'semantic_model' THEN p.payload->>'new_text' "
    "ELSE p.payload->>'statement' END AS statement, p.decided_at, "
    "p.support_distinct_users FROM improvement_proposals p "
    f"WHERE {visible_sql('p')} AND p.status = 'applied' "
    "AND p.target_kind IN ('memory', 'semantic_model') AND p.action <> 'retire' "
    "AND p.decided_at >= :since AND p.decided_at < :until "
    "AND coalesce(p.payload->>'scope', 'all') = 'all' "
    "AND coalesce(p.payload->>'admin_only', 'false') <> 'true' "
    "ORDER BY p.support_distinct_users DESC, p.decided_at DESC, p.id LIMIT :limit"
)
_EVIDENCE_FIELDS = (
    "source",
    "thread_id",
    "user_id",
    "signal_kind",
    "statement",
    "evidence_quote",
    "conversation_end",
    "legacy_item_id",
    "confirmed_by_user",
    "approved_upstream",
    "agent_id",
)


EVIDENCE_KIND_SIGNAL = "signal"
KEPT_QUOTE_IN_CONVERSATION = "quote_in_conversation"
_REPOINTED_FIELDS = tuple(
    field for field in _EVIDENCE_FIELDS if field not in ("source", "thread_id", "conversation_end", "legacy_item_id")
)


NO_DOMAIN = "none"
CHECK_KINDS = (
    "queued",
    "checking",
    "verified",
    "no_gain",
    "failed",
    "could_not_check",
    "decided_without",
    "not_checked",
)


PASSED_TO_OWNERS_KEY = "passed_to_owners"
QUESTIONS_CHECKED_KEY = "questions_checked_at"
QUESTIONS_EXAMINED_KEY = "questions_examined_at"
DEFINITIONS_JUDGED_KEY = "definitions_judged"


@dataclass(frozen=True)
class ProposalFacets:
    actions: tuple[str, ...] = ()
    domain_ids: tuple[str, ...] = ()
    check_kinds: tuple[str, ...] = ()

    def without(self, facet: str) -> ProposalFacets:
        return replace(self, **{facet: ()})


@dataclass(frozen=True)
class ProposalFacetCounts:
    action: dict[str, int]
    domain: dict[str, int]
    check: dict[str, int]


def initial_status(target_kind: str) -> str:
    return STATUS_DRAFTED if target_kind in CHECKED_TARGET_KINDS else STATUS_UNVERIFIED


def _empty_evidence_summary() -> dict[str, Any]:
    return {"evidence_count": 0, "signal_kinds": {}, "people": 0, "conversations": 0, "reviewer_ids": []}


def _proposal_id() -> str:
    return "prop_" + secrets.token_hex(8)


def _normalised(column) -> sa.ColumnElement:
    return sa.func.lower(sa.func.trim(sa.func.regexp_replace(column, r"\s+", " ", "g")))


def normalise_statement(text: Any) -> str:
    return " ".join(str(text or "").split()).lower()


def _promotion_live(conn: Connection, item: dict[str, Any]) -> bool:
    signals = MemorySignal.__table__
    row = conn.execute(
        sa.select(signals.c.withdrawn_at)
        .where(
            signals.c.source == item.get("source"),
            signals.c.thread_id == item.get("thread_id"),
            visible(signals),
        )
        .with_for_update()
    ).first()
    return row is not None and row.withdrawn_at is None


def _lock_live_promotions(conn: Connection, evidence: Sequence[dict]) -> None:
    promoted = {
        (str(item.get("source") or ""), str(item.get("thread_id") or "")): item
        for item in evidence
        if item.get("evidence_kind") == EVIDENCE_KIND_PROMOTION and item.get("withdrawn_at") is None
    }
    for key in sorted(promoted):
        if not _promotion_live(conn, promoted[key]):
            raise ValueError(PROMOTION_WITHDRAWN)
    direct = sorted({str(item[DIRECT_SIGNAL_KEY]) for item in evidence if item.get(DIRECT_SIGNAL_KEY)})
    if direct:
        signals = MemorySignal.__table__
        live = conn.execute(
            sa.select(signals.c.id)
            .where(signals.c.id.in_(direct), signals.c.withdrawn_at.is_(None), visible(signals))
            .order_by(signals.c.id)
            .with_for_update()
        ).all()
        if len(live) != len(direct):
            raise ValueError(SIGNAL_WITHDRAWN)


def statement_fingerprint(text: Any) -> str:
    return hashlib.sha256(normalise_statement(text).encode()).hexdigest()[:16]


def _evidence_key(evidence: dict[str, Any]) -> str:
    parts = [
        str(evidence.get("evidence_kind") or ""),
        str(evidence.get("source") or ""),
        str(evidence.get("thread_id") or ""),
        str(evidence.get("legacy_item_id") or ""),
        normalise_statement(evidence.get("statement")),
    ]
    if evidence.get("source") == ITEM_REPORT_SOURCE:
        parts.append(str(evidence.get("user_id") or ""))
    confirmed = evidence.get("confirmed_by_user")
    if confirmed is False:
        parts.append("unconfirmed")
    elif confirmed is True:
        parts.append("confirmed")
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:32]


def _captured_by(column: Any, conversation_end: datetime) -> Any:
    return column <= conversation_end


class ImprovementProposalsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._proposals = ImprovementProposal.__table__
        self._evidence = ImprovementProposalEvidence.__table__

    @contextmanager
    def _conn(self, conn: Connection | None) -> Iterator[Connection]:
        if conn is not None:
            yield conn
            return
        with self._engine.begin() as own:
            yield own

    def _insert_evidence(self, conn: Connection, proposal_id: str, evidence: Sequence[dict]) -> int:
        added = 0
        for item in evidence:
            kind = item.get("evidence_kind")
            if kind not in EVIDENCE_KINDS:
                raise ValueError(f"unknown_evidence_kind:{kind}")
            values = {field: item.get(field) for field in _EVIDENCE_FIELDS}
            values["statement"] = values["statement"] or ""
            values["evidence_quote"] = values["evidence_quote"] or ""
            stmt = (
                pg_insert(self._evidence)
                .values(
                    id="pev_" + secrets.token_hex(8),
                    proposal_id=proposal_id,
                    evidence_kind=kind,
                    evidence_key=_evidence_key(item),
                    **values,
                )
                .on_conflict_do_nothing(constraint="uq_improvement_proposal_evidence_key")
                .returning(self._evidence.c.id)
            )
            if conn.execute(stmt).first() is not None:
                added += 1
        return added

    def _refresh_support(self, conn: Connection, proposal_id: str) -> None:
        support = (
            sa.select(sa.func.count(sa.distinct(self._evidence.c.user_id)))
            .where(
                self._evidence.c.proposal_id == proposal_id,
                self._evidence.c.user_id.is_not(None),
                self._evidence.c.confirmed_by_user.is_not(False),
                self._evidence.c.withdrawn_at.is_(None),
                self._evidence.c.evidence_kind.notin_(NOT_SUPPORT_KINDS),
                visible(self._evidence),
                sa.or_(
                    self._evidence.c.signal_kind.is_distinct_from(SOURCE_GAP_SIGNAL),
                    sa.exists().where(
                        self._proposals.c.id == proposal_id,
                        self._proposals.c.target_kind == TARGET_KIND_SOURCE_GAP,
                        visible(self._proposals),
                    ),
                ),
            )
            .scalar_subquery()
        )
        conn.execute(
            sa.update(self._proposals)
            .where(self._proposals.c.id == proposal_id)
            .values(support_distinct_users=support, updated_at=sa.func.now())
        )

    def create(
        self,
        *,
        action: str,
        subject: str,
        payload: dict[str, Any],
        target_id: str | None = None,
        created_by: str | None = None,
        directive_findings: list[dict] | None = None,
        evidence: Sequence[dict] = (),
        target_kind: str = TARGET_KIND_MEMORY,
        status: str | None = None,
        conn: Connection | None = None,
    ) -> dict:
        if action not in PROPOSAL_ACTIONS:
            raise ValueError(f"unknown_action:{action}")
        payload = {**payload, "scope": str(payload.get("scope") or ALL)}
        proposal_id = _proposal_id()
        with self._conn(conn) as c:
            _lock_live_promotions(c, evidence)
            c.execute(
                sa.insert(self._proposals).values(
                    id=proposal_id,
                    target_kind=target_kind,
                    action=action,
                    target_id=target_id,
                    status=status or initial_status(target_kind),
                    subject=subject,
                    payload=payload,
                    directive_findings=directive_findings or [],
                    created_by=created_by,
                )
            )
            self._insert_evidence(c, proposal_id, evidence)
            self._refresh_support(c, proposal_id)
            return self._get(c, proposal_id)

    def lock_live_evidence(self, evidence: Sequence[dict], *, conn: Connection) -> None:
        _lock_live_promotions(conn, evidence)

    def add_evidence(self, proposal_id: str, evidence: Sequence[dict], *, conn: Connection | None = None) -> int:
        with self._conn(conn) as c:
            _lock_live_promotions(c, evidence)
            proposal = self.lock(proposal_id, conn=c)
            if proposal is None or proposal["status"] not in OPEN_STATUSES:
                raise ValueError("proposal_not_open")
            added = self._insert_evidence(c, proposal_id, evidence)
            self._refresh_support(c, proposal_id)
            return added

    def _set_withdrawn(
        self, *, source: str, thread_id: str, withdrawn: bool, statement: str | None, conn: Connection | None
    ) -> list[str]:
        evidence = self._evidence
        state = evidence.c.withdrawn_at.is_(None) if withdrawn else evidence.c.withdrawn_at.is_not(None)
        matching = sa.and_(
            evidence.c.source == source,
            evidence.c.thread_id == thread_id,
            evidence.c.evidence_kind.notin_(NOT_SUPPORT_KINDS),
            state,
            visible(evidence),
        )
        with self._conn(conn) as c:
            c.execute(
                sa.select(self._proposals.c.id)
                .where(
                    visible(self._proposals),
                    self._proposals.c.id.in_(sa.select(evidence.c.proposal_id).where(matching)),
                )
                .order_by(self._proposals.c.id)
                .with_for_update()
            ).all()
            if statement is not None:
                wanted = normalise_statement(statement)
                candidates = c.execute(sa.select(evidence.c.id, evidence.c.statement).where(matching)).all()
                ids = [row.id for row in candidates if normalise_statement(row.statement) == wanted]
                if not ids:
                    return []
                matching = sa.and_(matching, evidence.c.id.in_(ids))
            rows = c.execute(
                sa.update(evidence)
                .where(matching)
                .values(withdrawn_at=sa.func.now() if withdrawn else None)
                .returning(evidence.c.proposal_id)
            ).all()
            proposal_ids = sorted(row.proposal_id for row in rows)
            for proposal_id in dict.fromkeys(proposal_ids):
                self._refresh_support(c, proposal_id)
            return proposal_ids

    def supersede_signal_evidence(
        self,
        *,
        source: str,
        thread_id: str,
        conversation_end: datetime,
        repoint: dict[tuple[str, str], dict[str, Any]],
        withdraw: set[tuple[str, str]],
        conn: Connection,
        keep: Callable[[dict[str, Any]], bool] | None = None,
        subjects: Mapping[tuple[str, str], str | None] | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        evidence = self._evidence
        candidates = sa.and_(
            evidence.c.source == source,
            evidence.c.thread_id == thread_id,
            evidence.c.evidence_kind == EVIDENCE_KIND_SIGNAL,
            _captured_by(evidence.c.conversation_end, conversation_end),
            evidence.c.withdrawn_at.is_(None),
            visible(evidence),
        )
        conn.execute(
            sa.select(self._proposals.c.id)
            .where(
                visible(self._proposals),
                self._proposals.c.id.in_(sa.select(evidence.c.proposal_id).where(candidates)),
            )
            .order_by(self._proposals.c.id)
            .with_for_update()
        ).all()
        rows = [dict(r._mapping) for r in conn.execute(sa.select(evidence).where(candidates).order_by(evidence.c.id))]
        keyed: dict[str, dict[str, dict[str, Any]]] = {}
        for existing in conn.execute(
            sa.select(evidence.c.id, evidence.c.proposal_id, evidence.c.evidence_key, evidence.c.withdrawn_at).where(
                evidence.c.proposal_id.in_(sorted({row["proposal_id"] for row in rows})), visible(evidence)
            )
        ):
            keyed.setdefault(existing.proposal_id, {})[existing.evidence_key] = {
                "id": existing.id,
                "withdrawn": existing.withdrawn_at is not None,
            }
        out: dict[str, list[dict[str, Any]]] = {"repointed": [], "withdrawn": [], "kept": []}
        for row in rows:
            key = (str(row["signal_kind"] or ""), normalise_statement(row["statement"]))
            replacement = repoint.get(key)
            if replacement is not None:
                values = {field: replacement.get(field) for field in _REPOINTED_FIELDS}
                values["statement"] = values["statement"] or ""
                values["evidence_quote"] = values["evidence_quote"] or ""
                values["conversation_end"] = conversation_end
                if row["kept_reason"] is None and all(values[field] == row[field] for field in values):
                    continue
                values["kept_reason"] = None
                values["kept_subject"] = None
                new_key = _evidence_key({**row, **values})
                held = keyed.setdefault(row["proposal_id"], {})
                holder = held.get(new_key) if new_key != row["evidence_key"] else None
                if holder is None:
                    conn.execute(
                        sa.update(evidence).where(evidence.c.id == row["id"]).values(evidence_key=new_key, **values)
                    )
                    held.pop(row["evidence_key"], None)
                    held[new_key] = {"id": row["id"], "withdrawn": False}
                elif holder["withdrawn"] and row["conversation_end"] != conversation_end:
                    conn.execute(
                        sa.update(evidence).where(evidence.c.id == row["id"]).values(withdrawn_at=sa.func.now())
                    )
                    held[row["evidence_key"]]["withdrawn"] = True
                    out["withdrawn"].append(row)
                    continue
                else:
                    conn.execute(
                        sa.update(evidence).where(evidence.c.id == row["id"]).values(withdrawn_at=sa.func.now())
                    )
                    held[row["evidence_key"]]["withdrawn"] = True
                    if holder["withdrawn"]:
                        conn.execute(
                            sa.update(evidence).where(evidence.c.id == holder["id"]).values(withdrawn_at=None, **values)
                        )
                        holder["withdrawn"] = False
                out["repointed"].append(row)
            elif key in withdraw and keep is not None and keep(row):
                subject = (subjects or {}).get(key) or row["kept_subject"]
                if (row["kept_reason"], row["kept_subject"]) != (KEPT_QUOTE_IN_CONVERSATION, subject):
                    conn.execute(
                        sa.update(evidence)
                        .where(evidence.c.id == row["id"])
                        .values(kept_reason=KEPT_QUOTE_IN_CONVERSATION, kept_subject=subject)
                    )
                out["kept"].append(row)
            elif key in withdraw:
                conn.execute(sa.update(evidence).where(evidence.c.id == row["id"]).values(withdrawn_at=sa.func.now()))
                out["withdrawn"].append(row)
        for proposal_id in sorted({row["proposal_id"] for row in out["repointed"] + out["withdrawn"]}):
            self._refresh_support(conn, proposal_id)
        return out

    def withdraw_evidence_rows(
        self, *, source: str, thread_id: str, statement: str | None = None, conn: Connection | None = None
    ) -> list[str]:
        return self._set_withdrawn(source=source, thread_id=thread_id, withdrawn=True, statement=statement, conn=conn)

    def kept_signal_evidence(
        self,
        *,
        source: str,
        thread_id: str,
        conversation_end: datetime,
        conn: Connection,
        reader: MemoryReader,
    ) -> list[dict[str, Any]]:
        reader.require_organisation()
        evidence = self._evidence
        stmt = (
            sa.select(
                evidence.c.signal_kind, evidence.c.kept_subject, evidence.c.statement, evidence.c.conversation_end
            )
            .where(
                evidence.c.source == source,
                evidence.c.thread_id == thread_id,
                evidence.c.evidence_kind == EVIDENCE_KIND_SIGNAL,
                _captured_by(evidence.c.conversation_end, conversation_end),
                evidence.c.withdrawn_at.is_(None),
                evidence.c.kept_reason.is_not(None),
                visible(evidence),
            )
            .order_by(evidence.c.id)
        )
        return [
            {
                "signal_kind": row.signal_kind,
                "subject": row.kept_subject,
                "statement": row.statement,
                "conversation_end": row.conversation_end,
            }
            for row in conn.execute(stmt)
        ]

    def give_way_kept_evidence(
        self, proposal_id: str, incoming: Sequence[dict], *, conn: Connection
    ) -> list[dict[str, Any]]:
        evidence = self._evidence
        withdrawn: list[dict[str, Any]] = []
        for item in incoming:
            if item.get("evidence_kind") != EVIDENCE_KIND_SIGNAL or item.get("conversation_end") is None:
                continue
            if not item.get("source") or not item.get("thread_id"):
                continue
            key = _evidence_key(item)
            backed = conn.execute(
                sa.select(evidence.c.id).where(
                    evidence.c.proposal_id == proposal_id,
                    evidence.c.evidence_key == key,
                    evidence.c.withdrawn_at.is_(None),
                    evidence.c.kept_reason.is_(None),
                    visible(evidence),
                )
            ).first()
            if backed is None:
                continue
            withdrawn.extend(
                dict(r._mapping)
                for r in conn.execute(
                    sa.update(evidence)
                    .where(
                        evidence.c.proposal_id == proposal_id,
                        evidence.c.evidence_kind == EVIDENCE_KIND_SIGNAL,
                        evidence.c.source == item["source"],
                        evidence.c.thread_id == item["thread_id"],
                        evidence.c.kept_reason == KEPT_QUOTE_IN_CONVERSATION,
                        evidence.c.withdrawn_at.is_(None),
                        evidence.c.conversation_end <= item["conversation_end"],
                        evidence.c.evidence_key != key,
                    )
                    .values(withdrawn_at=sa.func.now())
                    .returning(evidence)
                )
            )
        if withdrawn:
            self._refresh_support(conn, proposal_id)
        return sorted(withdrawn, key=lambda row: row["id"])

    def restore_signal_evidence(self, evidence_ids: Sequence[str], *, conn: Connection) -> list[dict[str, Any]]:
        evidence = self._evidence
        matching = sa.and_(
            evidence.c.id.in_(sorted(set(evidence_ids))),
            evidence.c.evidence_kind == EVIDENCE_KIND_SIGNAL,
            evidence.c.withdrawn_at.is_not(None),
            visible(evidence),
        )
        conn.execute(
            sa.select(self._proposals.c.id)
            .where(
                visible(self._proposals),
                self._proposals.c.id.in_(sa.select(evidence.c.proposal_id).where(matching)),
            )
            .order_by(self._proposals.c.id)
            .with_for_update()
        ).all()
        rows = [
            dict(r._mapping)
            for r in conn.execute(
                sa.update(evidence)
                .where(matching)
                .values(withdrawn_at=None, kept_reason=KEPT_QUOTE_IN_CONVERSATION)
                .returning(evidence)
            )
        ]
        for proposal_id in sorted({row["proposal_id"] for row in rows}):
            self._refresh_support(conn, proposal_id)
        return sorted(rows, key=lambda row: row["id"])

    def restore_evidence(
        self, *, source: str, thread_id: str, statement: str | None = None, conn: Connection | None = None
    ) -> list[str]:
        return self._set_withdrawn(source=source, thread_id=thread_id, withdrawn=False, statement=statement, conn=conn)

    def open_withdrawal_proposals(
        self,
        *,
        source: str,
        thread_id: str,
        created_by: str,
        statement: str | None = None,
        reader: MemoryReader,
    ) -> list[str]:
        reader.require_organisation()
        proposals, evidence = self._proposals, self._evidence
        candidates = sa.select(proposals.c.id).where(
            proposals.c.created_by == created_by,
            proposals.c.status.in_(OPEN_STATUSES),
            reader.proposal_clause(proposals),
            proposals.c.id.in_(
                sa.select(evidence.c.proposal_id).where(
                    evidence.c.evidence_kind == EVIDENCE_KIND_WITHDRAWAL,
                    evidence.c.source == source,
                    evidence.c.thread_id == thread_id,
                    visible(evidence),
                )
            ),
        )
        stmt = (
            sa.select(evidence.c.proposal_id, evidence.c.source, evidence.c.thread_id, evidence.c.statement)
            .where(
                evidence.c.proposal_id.in_(candidates),
                evidence.c.evidence_kind == EVIDENCE_KIND_WITHDRAWAL,
                visible(evidence),
            )
            .order_by(evidence.c.proposal_id)
        )
        wanted = None if statement is None else normalise_statement(statement)
        verdict: dict[str, bool] = {}
        with self._engine.connect() as conn:
            for row in conn.execute(stmt):
                own = (row.source, row.thread_id) == (source, thread_id) and (
                    wanted is None or normalise_statement(row.statement) == wanted
                )
                verdict[row.proposal_id] = verdict.get(row.proposal_id, True) and own
        return [proposal_id for proposal_id, own in verdict.items() if own]

    def with_live_evidence(self, proposal_ids: Sequence[str], *, conn: Connection, reader: MemoryReader) -> set[str]:
        reader.require_organisation()
        wanted = list(dict.fromkeys(proposal_ids))
        if not wanted:
            return set()
        evidence = self._evidence
        stmt = sa.select(sa.distinct(evidence.c.proposal_id)).where(
            evidence.c.proposal_id.in_(wanted),
            evidence.c.proposal_id.in_(self._admitted(reader)),
            evidence.c.withdrawn_at.is_(None),
            evidence.c.evidence_kind.notin_(NOT_SUPPORT_KINDS),
            visible(evidence),
        )
        return {row[0] for row in conn.execute(stmt)}

    def evidence_withdrawn_at(
        self, proposal_ids: Sequence[str], *, reader: MemoryReader, conn: Connection | None = None
    ) -> dict[str, datetime]:
        reader.require_organisation()
        wanted = list(dict.fromkeys(proposal_ids))
        if not wanted:
            return {}
        stmt = self._withdrawn_support().where(
            self._evidence.c.proposal_id.in_(wanted), self._evidence.c.proposal_id.in_(self._admitted(reader))
        )
        if conn is not None:
            return {row[0]: row[1] for row in conn.execute(stmt)}
        with self._engine.connect() as own:
            return {row[0]: row[1] for row in own.execute(stmt)}

    def open_with_withdrawn_evidence(self, *, before: datetime, reader: MemoryReader) -> list[str]:
        reader.require_organisation()
        proposals = self._proposals
        withdrawn = self._withdrawn_support().subquery()
        stmt = (
            sa.select(proposals.c.id)
            .join(withdrawn, withdrawn.c.proposal_id == proposals.c.id)
            .where(
                proposals.c.target_kind == TARGET_KIND_MEMORY,
                proposals.c.status.in_(OPEN_STATUSES),
                visible(proposals),
                proposals.c.id.in_(self._admitted(reader)),
                withdrawn.c.withdrawn_at <= before,
            )
            .order_by(proposals.c.created_at, proposals.c.id)
        )
        with self._engine.connect() as conn:
            return [row[0] for row in conn.execute(stmt)]

    def _withdrawn_support(self) -> sa.Select:
        evidence = self._evidence
        support = evidence.c.evidence_kind.notin_(NOT_SUPPORT_KINDS)
        return (
            sa.select(evidence.c.proposal_id, sa.func.max(evidence.c.withdrawn_at).label("withdrawn_at"))
            .where(support, visible(evidence))
            .group_by(evidence.c.proposal_id)
            .having(sa.func.count().filter(evidence.c.withdrawn_at.is_(None)) == 0)
        )

    def has_open_for_target(
        self,
        *,
        target_id: str,
        action: str,
        evidence_kind: str | None = None,
        conn: Connection,
        reader: MemoryReader,
    ) -> bool:
        reader.require_organisation()
        proposals = self._proposals
        stmt = sa.select(proposals.c.id).where(
            proposals.c.target_kind == TARGET_KIND_MEMORY,
            proposals.c.target_id == target_id,
            proposals.c.action == action,
            proposals.c.status.in_(OPEN_STATUSES),
            reader.proposal_clause(proposals),
        )
        if evidence_kind is not None:
            stmt = stmt.where(
                proposals.c.id.in_(
                    sa.select(self._evidence.c.proposal_id).where(
                        self._evidence.c.evidence_kind == evidence_kind, visible(self._evidence)
                    )
                )
            )
        return conn.execute(stmt.limit(1)).first() is not None

    def retire_targets_by_decision(self, decision_ids: Sequence[str], *, reader: MemoryReader) -> dict[str, list[str]]:
        reader.require_organisation()
        wanted = [d for d in dict.fromkeys(decision_ids) if d]
        if not wanted:
            return {}
        proposals = self._proposals
        decision: sa.ColumnElement[str] = sa.literal_column("(improvement_proposals.payload ->> 'decision_id')")
        stmt = (
            sa.select(decision, proposals.c.target_id)
            .where(
                visible(proposals),
                sa.text(f"improvement_proposals.target_kind = '{TARGET_KIND_MEMORY}'"),
                sa.text("improvement_proposals.action = 'retire'"),
                proposals.c.target_id.is_not(None),
                proposals.c.status.in_((*OPEN_STATUSES, STATUS_APPLIED)),
                decision.in_(wanted),
            )
            .order_by(proposals.c.created_at, proposals.c.id)
        )
        found: dict[str, list[str]] = {}
        with self._engine.connect() as conn:
            for decision_id, target_id in conn.execute(stmt):
                if target_id not in found.setdefault(decision_id, []):
                    found[decision_id].append(target_id)
        return found

    def retire_decisions_for_items(
        self, item_ids: Sequence[str], *, reader: MemoryReader
    ) -> dict[str, list[tuple[str, str]]]:
        reader.require_organisation()
        wanted = [i for i in dict.fromkeys(item_ids) if i]
        if not wanted:
            return {}
        proposals = self._proposals
        decision = proposals.c.payload.op("->>")("decision_id")
        stmt = (
            sa.select(proposals.c.target_id, decision, proposals.c.status)
            .where(
                visible(proposals),
                proposals.c.target_kind == TARGET_KIND_MEMORY,
                proposals.c.action == "retire",
                proposals.c.target_id.in_(wanted),
                proposals.c.status.in_((*OPEN_STATUSES, STATUS_APPLIED)),
                decision.is_not(None),
            )
            .order_by(proposals.c.created_at.desc(), proposals.c.id)
        )
        found: dict[str, list[tuple[str, str]]] = {}
        with self._engine.connect() as conn:
            for target_id, decision_id, status in conn.execute(stmt):
                found.setdefault(target_id, []).append((decision_id, status))
        return found

    def open_conflicts_about(
        self, item_ids: Sequence[str], *, reader: MemoryReader, conn: Connection | None = None
    ) -> list[str]:
        reader.require_organisation()
        named = sorted({str(i) for i in item_ids if i})
        if not named:
            return []
        proposals = self._proposals
        listed = proposals.c.payload["conflict_item_ids"]
        stmt = (
            sa.select(proposals.c.id)
            .where(
                proposals.c.target_kind == TARGET_KIND_MEMORY,
                proposals.c.status.in_(OPEN_STATUSES),
                sa.or_(
                    sa.and_(proposals.c.action == "resolve_conflict", proposals.c.target_id.in_(named)),
                    sa.and_(
                        sa.func.jsonb_typeof(listed) == "array",
                        listed.has_any(sa.cast(named, ARRAY(sa.String))),
                    ),
                ),
                reader.proposal_clause(proposals),
            )
            .order_by(proposals.c.created_at, proposals.c.id)
        )
        with self._conn(conn) as c:
            return [row[0] for row in c.execute(stmt)]

    def delete_evidence_for_threads(self, keys: Sequence[tuple[str, str]]) -> int:
        wanted = [(source, thread_id) for source, thread_id in dict.fromkeys(keys) if source and thread_id]
        evidence = self._evidence
        touched: set[str] = set()
        deleted = 0
        with self._engine.begin() as conn:
            for start in range(0, len(wanted), _CHUNK):
                chunk = wanted[start : start + _CHUNK]
                rows = conn.execute(
                    sa.delete(evidence)
                    .where(sa.tuple_(evidence.c.source, evidence.c.thread_id).in_(chunk))
                    .returning(evidence.c.proposal_id)
                ).all()
                deleted += len(rows)
                touched.update(row[0] for row in rows)
            for proposal_id in sorted(touched):
                self._refresh_support(conn, proposal_id)
        return deleted

    def handled_statements(
        self,
        *,
        source: str,
        thread_id: str,
        include_unconfirmed: bool = True,
        target_kind: str = TARGET_KIND_MEMORY,
        reader: MemoryReader,
    ) -> set[str]:
        reader.require_organisation()
        evidence, proposals = self._evidence, self._proposals
        stmt = (
            sa.select(evidence.c.statement)
            .join(proposals, proposals.c.id == evidence.c.proposal_id)
            .where(
                evidence.c.source == source,
                evidence.c.thread_id == thread_id,
                evidence.c.evidence_kind.notin_(NOT_SUPPORT_KINDS),
                proposals.c.target_kind == target_kind,
                visible(evidence),
                reader.proposal_clause(proposals),
            )
        )
        if not include_unconfirmed:
            stmt = stmt.where(evidence.c.confirmed_by_user.is_not(False))
        with self._engine.connect() as conn:
            return {normalise_statement(row[0]) for row in conn.execute(stmt)}

    def open_proposal_with_statement(
        self,
        statement_norm: str,
        *,
        target_kind: str = TARGET_KIND_MEMORY,
        target_id: str | None = None,
        scopes: Collection[str] | None = None,
        reader: MemoryReader,
    ) -> str | None:
        reader.require_organisation()
        evidence, proposals = self._evidence, self._proposals
        stmt = (
            sa.select(evidence.c.proposal_id)
            .join(proposals, proposals.c.id == evidence.c.proposal_id)
            .where(
                _normalised(evidence.c.statement) == statement_norm,
                evidence.c.evidence_kind.notin_(NOT_SUPPORT_KINDS),
                proposals.c.target_kind == target_kind,
                proposals.c.status.in_(OPEN_STATUSES),
                visible(evidence),
                reader.proposal_clause(proposals),
            )
            .order_by(proposals.c.created_at, proposals.c.id)
            .limit(1)
        )
        if target_id is not None:
            stmt = stmt.where(proposals.c.target_id == target_id)
        if scopes is not None:
            stmt = stmt.where(sa.func.coalesce(proposals.c.payload["scope"].astext, ALL).in_(list(scopes)))
        with self._engine.connect() as conn:
            return conn.execute(stmt).scalar()

    def rejected_lessons(
        self, *, limit: int, target_kind: str = TARGET_KIND_MEMORY, reader: MemoryReader
    ) -> list[dict]:
        reader.require_organisation()
        proposals = self._proposals
        reopened = sa.select(proposals.c.payload[REOPENS_PROPOSAL_KEY].astext).where(
            proposals.c.target_kind == target_kind,
            proposals.c.payload[REOPENS_PROPOSAL_KEY].astext.is_not(None),
            visible(proposals),
        )
        stmt = (
            sa.select(proposals)
            .where(
                proposals.c.target_kind == target_kind,
                proposals.c.status == STATUS_REJECTED,
                proposals.c.id.notin_(reopened),
                reader.proposal_clause(proposals),
            )
            .order_by(proposals.c.decided_at.desc().nulls_last(), proposals.c.id)
            .limit(limit)
        )
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]

    @staticmethod
    def _new_teachers(proposal: dict, evidence: dict[str, Any]) -> int:
        decided_at = proposal["decided_at"]
        rows = proposal["evidence"]
        earlier = {
            r["user_id"] for r in rows if r["user_id"] and (r["conversation_end"] or r["created_at"]) <= decided_at
        }
        later = {
            r["user_id"]
            for r in rows
            if r["user_id"]
            and r["conversation_end"] is not None
            and r["conversation_end"] > decided_at
            and r["confirmed_by_user"] is not False
            and r["withdrawn_at"] is None
            and r["evidence_kind"] not in NOT_SUPPORT_KINDS
        }
        user, ended = evidence.get("user_id"), evidence.get("conversation_end")
        if user and ended is not None and ended > decided_at and evidence.get("confirmed_by_user") is not False:
            later.add(user)
        return len(later - earlier)

    def record_reteaching(self, proposal_id: str, evidence: dict[str, Any], *, reopen_at: int) -> int | None:
        with self._engine.begin() as conn:
            _lock_live_promotions(conn, [evidence])
            proposal = self.lock(proposal_id, conn=conn)
            if proposal is None or proposal["status"] != STATUS_REJECTED or proposal["decided_at"] is None:
                return None
            proposal["evidence"] = self._evidence_rows(conn, proposal_id)
            new_teachers = self._new_teachers(proposal, evidence)
            if new_teachers < reopen_at:
                self._insert_evidence(conn, proposal_id, [evidence])
                self._refresh_support(conn, proposal_id)
            return new_teachers

    def _evidence_rows(self, conn: Connection, proposal_id: str) -> list[dict]:
        rows = conn.execute(
            sa.select(self._evidence)
            .where(
                self._evidence.c.proposal_id == proposal_id,
                visible(self._evidence),
                sa.text(session_content_visible_sql(self._evidence.name)),
            )
            .order_by(self._evidence.c.created_at, self._evidence.c.id),
            with_run(),
        )
        return [dict(r._mapping) for r in rows]

    def evidence_rows(self, proposal_id: str, *, conn: Connection, reader: MemoryReader) -> list[dict]:
        reader.require_organisation()
        if not conn.execute(self._admitted(reader).where(self._proposals.c.id == proposal_id)).first():
            return []
        return self._evidence_rows(conn, proposal_id)

    def _admitted(self, reader: MemoryReader) -> sa.Select:
        return sa.select(self._proposals.c.id).where(reader.proposal_clause(self._proposals))

    def _get(self, conn: Connection, proposal_id: str, reader: MemoryReader | None = None) -> dict | None:
        stmt = sa.select(self._proposals).where(
            self._proposals.c.id == proposal_id,
            self._proposals.c.target_kind != TARGET_KIND_DATA_REQUEST,
            visible(self._proposals),
        )
        if reader is not None:
            stmt = stmt.where(reader.proposal_clause(self._proposals))
        row = conn.execute(stmt).first()
        if row is None:
            return None
        out = dict(row._mapping)
        out["evidence"] = self._evidence_rows(conn, proposal_id)
        return out

    def admin_only_ids(self, proposal_ids: Sequence[str], *, reader: MemoryReader) -> set[str]:
        reader.require_organisation()
        wanted = [pid for pid in dict.fromkeys(proposal_ids) if pid]
        if not wanted:
            return set()
        proposals = self._proposals
        stmt = sa.select(proposals.c.id).where(
            proposals.c.id.in_(wanted),
            proposals.c.payload["admin_only"].astext == "true",
            reader.proposal_clause(proposals),
        )
        with self._engine.connect() as conn:
            return {row[0] for row in conn.execute(stmt)}

    def evidence_for_proposals(self, proposal_ids: Sequence[str], *, limit: int, reader: MemoryReader) -> list[dict]:
        reader.require_organisation()
        wanted = list(dict.fromkeys(proposal_ids))
        if not wanted:
            return []
        evidence = self._evidence
        stmt = (
            sa.select(evidence)
            .where(
                evidence.c.proposal_id.in_(wanted),
                evidence.c.proposal_id.in_(self._admitted(reader)),
                visible(evidence),
                sa.text(session_content_visible_sql(evidence.name)),
            )
            .order_by(evidence.c.created_at.desc(), evidence.c.id)
            .limit(limit)
        )
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt, with_run())]

    def evidence_threads(self, proposal_ids: Sequence[str], *, reader: MemoryReader) -> dict[str, set[str]]:
        reader.require_organisation()
        wanted = list(dict.fromkeys(proposal_ids))
        threads: dict[str, set[str]] = {pid: set() for pid in wanted}
        if not wanted:
            return threads
        evidence = self._evidence
        stmt = sa.select(evidence.c.proposal_id, evidence.c.source, evidence.c.thread_id).where(
            evidence.c.proposal_id.in_(wanted),
            evidence.c.proposal_id.in_(self._admitted(reader)),
            evidence.c.withdrawn_at.is_(None),
            evidence.c.evidence_kind != EVIDENCE_KIND_WITHDRAWAL,
            evidence.c.thread_id.is_not(None),
            evidence.c.source.is_not(None),
            visible(evidence),
        )
        with self._engine.connect() as conn:
            for proposal_id, source, thread_id in conn.execute(stmt):
                threads[proposal_id].add(f"{source}/{thread_id}")
        return threads

    def evidence_summary(self, proposal_ids: Sequence[str], *, reader: MemoryReader) -> dict[str, dict[str, Any]]:
        reader.require_organisation()
        wanted = list(dict.fromkeys(proposal_ids))
        summary: dict[str, dict[str, Any]] = {pid: _empty_evidence_summary() for pid in wanted}
        if not wanted:
            return summary
        evidence = self._evidence
        live = sa.and_(
            evidence.c.proposal_id.in_(wanted),
            evidence.c.proposal_id.in_(self._admitted(reader)),
            evidence.c.withdrawn_at.is_(None),
            evidence.c.evidence_kind != EVIDENCE_KIND_WITHDRAWAL,
            visible(evidence),
        )
        by_kind = (
            sa.select(evidence.c.proposal_id, evidence.c.evidence_kind, evidence.c.signal_kind, sa.func.count())
            .where(live)
            .group_by(evidence.c.proposal_id, evidence.c.evidence_kind, evidence.c.signal_kind)
        )
        conversation = sa.case(
            (
                sa.and_(evidence.c.thread_id.is_not(None), evidence.c.source.in_(CONVERSATION_SOURCES)),
                sa.func.concat(evidence.c.source, ":", evidence.c.thread_id),
            ),
        )
        reviewer = sa.case((evidence.c.evidence_kind == EVIDENCE_KIND_REVIEWER, evidence.c.user_id))
        by_proposal = (
            sa.select(
                evidence.c.proposal_id,
                sa.func.count(sa.distinct(evidence.c.user_id)),
                sa.func.count(sa.distinct(conversation)),
                sa.func.array_remove(sa.func.array_agg(sa.distinct(reviewer)), None),
            )
            .where(live)
            .group_by(evidence.c.proposal_id)
        )
        with self._engine.connect() as conn:
            for proposal_id, evidence_kind, signal_kind, count in conn.execute(by_kind):
                entry = summary[proposal_id]
                entry["evidence_count"] += count
                kind = signal_kind or evidence_kind
                entry["signal_kinds"][kind] = entry["signal_kinds"].get(kind, 0) + count
            for proposal_id, people, conversations, reviewer_ids in conn.execute(by_proposal):
                summary[proposal_id].update(
                    people=int(people), conversations=int(conversations), reviewer_ids=sorted(reviewer_ids or [])
                )
        return summary

    def evidence_topics(self, proposal_ids: Sequence[str], *, reader: MemoryReader) -> dict[str, dict[str, Any]]:
        reader.require_organisation()
        wanted = list(dict.fromkeys(proposal_ids))
        if not wanted:
            return {}
        evidence = self._evidence
        paths = sa.table(
            "session_conversation_paths",
            sa.column("source"),
            sa.column("thread_id"),
            sa.column("placement"),
            sa.column("topic_id"),
            sa.column("topic_name"),
        )
        conversations = sa.func.count(sa.distinct(sa.tuple_(evidence.c.source, evidence.c.thread_id)))
        counted = (
            sa.select(
                evidence.c.proposal_id,
                paths.c.topic_id,
                paths.c.topic_name,
                conversations.label("conversations"),
            )
            .select_from(
                evidence.join(
                    paths, sa.and_(paths.c.source == evidence.c.source, paths.c.thread_id == evidence.c.thread_id)
                )
            )
            .where(
                evidence.c.proposal_id.in_(wanted),
                evidence.c.proposal_id.in_(self._admitted(reader)),
                evidence.c.withdrawn_at.is_(None),
                evidence.c.evidence_kind.notin_(NOT_SUPPORT_KINDS),
                paths.c.placement == "placed",
                visible(evidence),
                sa.text(not_private_sql(evidence.name)),
            )
            .group_by(evidence.c.proposal_id, paths.c.topic_id, paths.c.topic_name)
            .subquery()
        )
        stmt = (
            sa.select(counted)
            .distinct(counted.c.proposal_id)
            .order_by(counted.c.proposal_id, counted.c.conversations.desc(), counted.c.topic_id)
        )
        with self._engine.connect() as conn:
            return {
                row["proposal_id"]: {"topic_id": row["topic_id"], "topic_name": row["topic_name"]}
                for row in conn.execute(stmt, with_run()).mappings()
            }

    def get(self, proposal_id: str, *, reader: MemoryReader) -> dict | None:
        with self._engine.connect() as conn:
            return self._get(conn, proposal_id, reader)

    def count_open(
        self, target_kind: str, *, reader: MemoryReader, action: str | None = None, own_only: bool = False
    ) -> int:
        proposals = self._proposals
        stmt = sa.select(sa.func.count()).where(
            proposals.c.target_kind == target_kind,
            proposals.c.status.in_(OPEN_STATUSES),
            reader.proposal_clause(proposals),
        )
        if own_only:
            stmt = stmt.where(own_clause(proposals))
        if action is not None:
            stmt = stmt.where(proposals.c.action == action)
        with self._engine.connect() as conn:
            return int(conn.execute(stmt).scalar() or 0)

    def count_couldnt_check(self, *, reader: MemoryReader) -> int:
        proposals = self._proposals
        evaluations = MemoryCheckEvaluation.__table__
        latest_id = (
            sa.select(evaluations.c.id)
            .where(evaluations.c.proposal_id == proposals.c.id)
            .order_by(evaluations.c.started_at.desc(), evaluations.c.id.desc())
            .limit(1)
            .correlate(proposals)
            .scalar_subquery()
        )
        errored = (
            sa.select(sa.literal(1))
            .where(
                evaluations.c.id == latest_id,
                evaluations.c.status == STATUS_UNVERIFIED,
                sa.func.coalesce(evaluations.c.reason, "").notin_(CHECK_VERDICT_REASONS),
            )
            .exists()
        )
        stmt = sa.select(sa.func.count()).where(
            proposals.c.target_kind == TARGET_KIND_MEMORY,
            proposals.c.status.in_((STATUS_UNVERIFIED, STATUS_VERIFIED)),
            reader.proposal_clause(proposals),
            errored,
        )
        with self._engine.connect() as conn:
            return int(conn.execute(stmt).scalar() or 0)

    def oldest_verified(
        self, *, limit: int, reader: MemoryReader, after: tuple[datetime, str] | None = None
    ) -> list[tuple[datetime, str]]:
        proposals = self._proposals
        stmt = sa.select(proposals.c.created_at, proposals.c.id).where(
            proposals.c.target_kind == TARGET_KIND_MEMORY,
            proposals.c.status == STATUS_VERIFIED,
            reader.proposal_clause(proposals),
        )
        if after is not None:
            created, last_id = after
            stmt = stmt.where(
                sa.or_(
                    proposals.c.created_at > created,
                    sa.and_(proposals.c.created_at == created, proposals.c.id > last_id),
                )
            )
        stmt = stmt.order_by(proposals.c.created_at, proposals.c.id).limit(limit)
        with self._engine.connect() as conn:
            return [(row[0], str(row[1])) for row in conn.execute(stmt)]

    def _scoped(
        self,
        stmt,
        *,
        target_kind: str,
        domain_ids: Sequence[str] | None,
        include_unassigned: bool,
        action: str | None,
        include_admin_only: bool,
        metric_ids: Sequence[str] | None,
        reader: MemoryReader,
        query: str | None = None,
        facets: ProposalFacets | None = None,
        passed_within: Sequence[str] | None = None,
        query_blind: Sequence[str] = (),
    ):
        proposals = self._proposals
        stmt = stmt.where(proposals.c.target_kind == target_kind, reader.proposal_clause(proposals))
        if passed_within is not None:
            within = sa.cast(sa.literal(json.dumps(sorted(passed_within))), JSONB)
            stmt = stmt.where(
                proposals.c.payload.has_key(PASSED_TO_OWNERS_KEY),
                sa.func.jsonb_array_length(self._domain_ids_array()) > 0,
                self._domain_ids_array().contained_by(within),
            )
        if query:
            stmt = stmt.where(self._matches(query, query_blind))
        if action is not None:
            stmt = stmt.where(proposals.c.action == action)
        if facets is not None:
            stmt = self._faceted(stmt, facets)
        if not include_admin_only:
            stmt = stmt.where(proposals.c.payload["admin_only"].astext.is_distinct_from("true"))
        if domain_ids is not None:
            domains = proposals.c.payload["domain_ids"]
            is_array = sa.func.jsonb_typeof(domains) == "array"
            array_len = sa.case((is_array, sa.func.jsonb_array_length(domains)), else_=0)
            assigned = sa.and_(is_array, domains.has_any(sa.cast(list(domain_ids), ARRAY(sa.String))))
            unassigned = array_len == 0
            stmt = stmt.where(sa.or_(assigned, unassigned) if include_unassigned else assigned)
        if metric_ids is not None:
            stmt = stmt.where(
                proposals.c.payload["metric_id"].astext.in_(list(metric_ids)),
                sa.func.coalesce(proposals.c.payload["scope"].astext, "all") == "all",
            )
        return stmt

    def _domain_ids_array(self):
        domains = self._proposals.c.payload["domain_ids"]
        empty = sa.literal_column("'[]'::jsonb", JSONB)
        return sa.case((sa.func.jsonb_typeof(domains) == "array", domains), else_=empty)

    def _domain_clause(self, domain_ids: Sequence[str]):
        domains = self._domain_ids_array()
        named = [domain_id for domain_id in domain_ids if domain_id != NO_DOMAIN]
        clauses = []
        if named:
            clauses.append(domains.has_any(sa.cast(named, ARRAY(sa.String))))
        if NO_DOMAIN in domain_ids:
            clauses.append(sa.func.jsonb_array_length(domains) == 0)
        return sa.or_(*clauses)

    def _latest_check(self, column):
        proposals = self._proposals
        evaluations = MemoryCheckEvaluation.__table__
        edited_at = sa.cast(proposals.c.payload["statement_edited_at"].astext, evaluations.c.started_at.type)
        return (
            sa.select(column)
            .where(
                evaluations.c.proposal_id == proposals.c.id,
                sa.or_(edited_at.is_(None), evaluations.c.started_at > edited_at),
            )
            .order_by(evaluations.c.started_at.desc(), evaluations.c.id.desc())
            .limit(1)
            .correlate(proposals)
            .scalar_subquery()
        )

    def _check_kind(self):
        proposals = self._proposals
        evaluations = MemoryCheckEvaluation.__table__
        status = self._latest_check(evaluations.c.status)
        reason = self._latest_check(evaluations.c.reason)
        needs_person = proposals.c.payload[NEEDS_PERSON_KEY].astext
        undecided = proposals.c.status.notin_((STATUS_APPLIED, STATUS_REJECTED))
        return sa.case(
            (proposals.c.target_kind != TARGET_KIND_MEMORY, "not_checked"),
            (sa.or_(proposals.c.status == STATUS_EVALUATING, status == "running"), "checking"),
            (sa.and_(needs_person == "recheck_failed", undecided), "failed"),
            (sa.and_(needs_person.is_not(None), undecided), "could_not_check"),
            (
                sa.and_(
                    proposals.c.status.in_((STATUS_APPLIED, STATUS_REJECTED)),
                    sa.or_(status.is_(None), status == "abandoned"),
                ),
                "decided_without",
            ),
            (sa.or_(status.is_(None), proposals.c.status == STATUS_DRAFTED), "queued"),
            (status == STATUS_VERIFIED, "verified"),
            (status == "abandoned", "could_not_check"),
            (reason.in_(("no_lift", "checks_redrafted", "unproven")), "no_gain"),
            (reason == "regression", "failed"),
            else_="could_not_check",
        )

    def _faceted(self, stmt, facets: ProposalFacets):
        proposals = self._proposals
        if facets.actions:
            stmt = stmt.where(proposals.c.action.in_(facets.actions))
        if facets.domain_ids:
            stmt = stmt.where(self._domain_clause(facets.domain_ids))
        if facets.check_kinds:
            stmt = stmt.where(self._check_kind().in_(facets.check_kinds))
        return stmt

    def facet_counts(
        self,
        *,
        target_kind: str = TARGET_KIND_MEMORY,
        status: str | None = None,
        domain_ids: Sequence[str] | None = None,
        include_unassigned: bool = True,
        include_admin_only: bool = True,
        metric_ids: Sequence[str] | None = None,
        reader: MemoryReader,
        query: str | None = None,
        facets: ProposalFacets | None = None,
        passed_within: Sequence[str] | None = None,
        query_blind: Sequence[str] = (),
    ) -> ProposalFacetCounts:
        proposals = self._proposals
        kept = facets or ProposalFacets()

        def scoped(stmt, facet: str):
            stmt = self._scoped(
                stmt,
                target_kind=target_kind,
                domain_ids=domain_ids,
                include_unassigned=include_unassigned,
                action=None,
                include_admin_only=include_admin_only,
                metric_ids=metric_ids,
                reader=reader,
                query=query,
                facets=kept.without(facet),
                passed_within=passed_within,
                query_blind=query_blind,
            )
            return self._with_status(stmt, status)

        actions = scoped(sa.select(proposals.c.action, sa.func.count()), "actions").group_by(proposals.c.action)
        element = sa.func.jsonb_array_elements_text(self._domain_ids_array()).table_valued("value").lateral("domain")
        named = scoped(
            sa.select(element.c.value, sa.func.count()).select_from(proposals.join(element, sa.true())), "domain_ids"
        ).group_by(element.c.value)
        unassigned = scoped(sa.select(sa.func.count()), "domain_ids").where(
            sa.func.jsonb_array_length(self._domain_ids_array()) == 0
        )
        kind = self._check_kind().label("kind")
        checks = scoped(sa.select(kind, sa.func.count()), "check_kinds").group_by(kind)
        with self._engine.connect() as conn:
            domain = {str(value): int(count) for value, count in conn.execute(named)}
            empty = int(conn.execute(unassigned).scalar() or 0)
            if empty:
                domain[NO_DOMAIN] = empty
            return ProposalFacetCounts(
                action={str(value): int(count) for value, count in conn.execute(actions)},
                domain=domain,
                check={str(value): int(count) for value, count in conn.execute(checks)},
            )

    def suggested_scopes(self, *, reader: MemoryReader) -> list[str]:
        reader.require_organisation()
        suggested = self._proposals.c.payload[SUGGESTED_SCOPE_KEY].astext
        stmt = sa.select(suggested).where(suggested.is_not(None), visible(self._proposals)).distinct()
        with self._engine.connect() as conn:
            return [str(row[0]) for row in conn.execute(stmt)]

    def _matches(self, query: str, blind: Sequence[str] = ()):
        proposals = self._proposals
        pattern = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        payload = proposals.c.payload
        fields = [
            proposals.c.subject,
            payload["title"].astext,
            payload["statement"].astext,
            payload["new_text"].astext,
            payload["address"].astext,
            sa.func.translate(payload["address"].astext, "_-", "  "),
        ]
        matched = sa.or_(*(sa.func.coalesce(field, "").ilike(pattern, escape="\\") for field in fields))
        if not blind:
            return matched
        suggested = payload[SUGGESTED_SCOPE_KEY].astext
        return sa.and_(matched, sa.or_(suggested.is_(None), suggested.notin_(sorted(blind))))

    def _with_status(self, stmt, status: str | None):
        if status == STATUS_OPEN:
            return stmt.where(self._proposals.c.status.in_(OPEN_STATUSES))
        if status is not None:
            return stmt.where(self._proposals.c.status == status)
        return stmt

    def list(
        self,
        *,
        target_kind: str = TARGET_KIND_MEMORY,
        status: str | None = None,
        domain_ids: Sequence[str] | None = None,
        include_unassigned: bool = True,
        limit: int | None = 50,
        after: tuple[datetime, str] | None = None,
        action: str | None = None,
        include_admin_only: bool = True,
        metric_ids: Sequence[str] | None = None,
        reader: MemoryReader,
        query: str | None = None,
        facets: ProposalFacets | None = None,
        passed_within: Sequence[str] | None = None,
        query_blind: Sequence[str] = (),
    ) -> list[dict]:
        proposals = self._proposals
        stmt = self._scoped(
            sa.select(proposals),
            target_kind=target_kind,
            domain_ids=domain_ids,
            include_unassigned=include_unassigned,
            action=action,
            include_admin_only=include_admin_only,
            metric_ids=metric_ids,
            reader=reader,
            query=query,
            facets=facets,
            passed_within=passed_within,
            query_blind=query_blind,
        )
        if after is not None:
            created, last_id = after
            stmt = stmt.where(
                sa.or_(
                    proposals.c.created_at < created,
                    sa.and_(proposals.c.created_at == created, proposals.c.id > last_id),
                )
            )
        stmt = self._with_status(stmt, status).order_by(proposals.c.created_at.desc(), proposals.c.id).limit(limit)
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]

    def count_by_status(
        self,
        *,
        target_kind: str = TARGET_KIND_MEMORY,
        domain_ids: Sequence[str] | None = None,
        include_unassigned: bool = True,
        action: str | None = None,
        include_admin_only: bool = True,
        metric_ids: Sequence[str] | None = None,
        reader: MemoryReader,
        query: str | None = None,
        facets: ProposalFacets | None = None,
        passed_within: Sequence[str] | None = None,
        query_blind: Sequence[str] = (),
        own_only: bool = False,
    ) -> dict[str, int]:
        proposals = self._proposals
        stmt = self._scoped(
            sa.select(proposals.c.status, sa.func.count()),
            target_kind=target_kind,
            domain_ids=domain_ids,
            include_unassigned=include_unassigned,
            action=action,
            include_admin_only=include_admin_only,
            metric_ids=metric_ids,
            reader=reader,
            query=query,
            facets=facets,
            passed_within=passed_within,
            query_blind=query_blind,
        ).group_by(proposals.c.status)
        if own_only:
            stmt = stmt.where(own_clause(proposals))
        with self._engine.connect() as conn:
            return {status: int(count) for status, count in conn.execute(stmt)}

    def lock(self, proposal_id: str, *, conn: Connection) -> dict | None:
        row = conn.execute(
            sa.select(self._proposals)
            .where(
                self._proposals.c.id == proposal_id,
                self._proposals.c.target_kind != TARGET_KIND_DATA_REQUEST,
                visible(self._proposals),
            )
            .with_for_update()
        ).first()
        return dict(row._mapping) if row is not None else None

    def mark_decided(
        self,
        proposal_id: str,
        *,
        status: str,
        decided_by: str | None,
        note: str | None,
        policy_decision: str,
        payload: dict[str, Any],
        directive_findings: list[dict],
        conn: Connection,
    ) -> None:
        conn.execute(
            sa.update(self._proposals)
            .where(self._proposals.c.id == proposal_id)
            .values(
                status=status,
                decided_by=decided_by,
                decision_note=note,
                policy_decision=policy_decision,
                payload=payload,
                directive_findings=directive_findings,
                decided_at=sa.func.now(),
                updated_at=sa.func.now(),
            )
        )

    def rejected_by(self, decided_by: str, *, target_kind: str, reader: MemoryReader) -> list[str]:
        reader.require_organisation()
        proposals = self._proposals
        stmt = (
            sa.select(proposals.c.id)
            .where(
                proposals.c.status == STATUS_REJECTED,
                proposals.c.decided_by == decided_by,
                proposals.c.target_kind == target_kind,
                reader.proposal_clause(proposals),
                own_clause(proposals),
            )
            .order_by(proposals.c.decided_at, proposals.c.id)
        )
        with self._engine.connect() as conn:
            return [str(row.id) for row in conn.execute(stmt)]

    def reopen_rejected(self, proposal_id: str, *, decided_by: str) -> bool:
        proposals = self._proposals
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.update(proposals)
                .where(
                    proposals.c.id == proposal_id,
                    proposals.c.status == STATUS_REJECTED,
                    proposals.c.decided_by == decided_by,
                )
                .values(
                    status=STATUS_DRAFTED,
                    decided_by=None,
                    decision_note=None,
                    policy_decision=None,
                    decided_at=None,
                    updated_at=sa.func.now(),
                )
            )
        return result.rowcount > 0

    def requeue_with_payload(
        self, proposal_id: str, *, payload: dict[str, Any], directive_findings: list[dict], conn: Connection
    ) -> None:
        conn.execute(
            sa.update(self._proposals)
            .where(self._proposals.c.id == proposal_id)
            .values(
                status=STATUS_DRAFTED,
                payload=sa.cast({k: v for k, v in payload.items() if k != NEEDS_PERSON_KEY}, JSONB).op("||")(
                    sa.func.jsonb_build_object(STATEMENT_EDITED_AT_KEY, sa.func.now())
                ),
                directive_findings=directive_findings,
                updated_at=sa.func.now(),
            )
        )

    def rewrite_payload(
        self,
        proposal_id: str,
        *,
        payload: dict[str, Any],
        directive_findings: list[dict],
        conn: Connection,
        subject: str | None = None,
    ) -> bool:
        proposals = self._proposals
        values: dict[str, Any] = {"payload": payload, "directive_findings": directive_findings}
        if subject:
            values["subject"] = subject
        result = conn.execute(
            sa.update(proposals)
            .where(proposals.c.id == proposal_id, proposals.c.status.in_(OPEN_STATUSES))
            .values(**values, updated_at=sa.func.now())
        )
        return (result.rowcount or 0) == 1

    def move_evidence_rows(self, evidence_ids: Sequence[str], from_id: str, to_id: str, *, conn: Connection) -> int:
        if not evidence_ids:
            return 0
        evidence = self._evidence
        moved = conn.execute(
            sa.update(evidence)
            .where(
                evidence.c.id.in_(list(evidence_ids)),
                evidence.c.proposal_id == from_id,
                evidence.c.withdrawn_at.is_(None),
            )
            .values(proposal_id=to_id)
        ).rowcount
        self._refresh_support(conn, to_id)
        self._refresh_support(conn, from_id)
        return int(moved or 0)

    def move_evidence(self, from_id: str, to_id: str, *, conn: Connection) -> int:
        evidence = self._evidence
        live = sa.select(evidence.c.evidence_key).where(
            evidence.c.proposal_id == from_id, evidence.c.withdrawn_at.is_(None), visible(evidence)
        )
        conn.execute(
            sa.update(evidence)
            .where(
                evidence.c.proposal_id == to_id,
                evidence.c.withdrawn_at.is_not(None),
                evidence.c.evidence_key.in_(live),
            )
            .values(
                evidence_kind=EVIDENCE_KIND_WITHDRAWAL,
                evidence_key=sa.func.left(sa.func.md5(evidence.c.evidence_key + f":superseded-by:{from_id}"), 32),
            )
        )
        kept = sa.select(evidence.c.evidence_key).where(evidence.c.proposal_id == to_id, visible(evidence))
        moved = conn.execute(
            sa.update(evidence)
            .where(evidence.c.proposal_id == from_id, evidence.c.evidence_key.notin_(kept))
            .values(proposal_id=to_id)
        ).rowcount
        self._refresh_support(conn, to_id)
        self._refresh_support(conn, from_id)
        return int(moved)

    def mark_merged(self, proposal_id: str, *, into: str, decided_by: str | None, conn: Connection) -> None:
        proposals = self._proposals
        conn.execute(
            sa.update(proposals)
            .where(proposals.c.id == proposal_id)
            .values(
                status=STATUS_MERGED,
                decided_by=decided_by,
                decision_note=f"Merged into {into}.",
                policy_decision="review",
                payload=proposals.c.payload.op("||")(sa.func.jsonb_build_object(MERGED_INTO_KEY, into)),
                decided_at=sa.func.now(),
                updated_at=sa.func.now(),
            )
        )

    def drop_payload_key(self, proposal_id: str, key: str, *, conn: Connection) -> None:
        conn.execute(
            sa.update(self._proposals)
            .where(self._proposals.c.id == proposal_id)
            .values(payload=self._proposals.c.payload.op("-")(key), updated_at=sa.func.now())
        )

    def move_to_memory(
        self, proposal_id: str, *, payload: dict[str, Any], directive_findings: list[dict], conn: Connection
    ) -> None:
        conn.execute(
            sa.update(self._proposals)
            .where(self._proposals.c.id == proposal_id)
            .values(
                target_kind=TARGET_KIND_MEMORY,
                status=STATUS_DRAFTED,
                payload=payload,
                directive_findings=directive_findings,
                updated_at=sa.func.now(),
            )
        )
        self._refresh_support(conn, proposal_id)

    def claim_for_evaluation(
        self,
        *,
        limit: int,
        proposal_ids: Sequence[str] | None = None,
        target_kinds: Collection[str] = CHECKED_TARGET_KINDS,
    ) -> list[dict]:
        proposals = self._proposals
        select = sa.select(proposals.c.id).where(
            proposals.c.target_kind.in_(list(target_kinds)),
            proposals.c.status == STATUS_DRAFTED,
            visible(proposals),
            own_clause(proposals),
        )
        if proposal_ids is not None:
            select = select.where(proposals.c.id.in_(list(proposal_ids)))
        with self._engine.begin() as conn:
            ids = [
                row[0]
                for row in conn.execute(
                    select.order_by(
                        sa.case((proposals.c.target_kind == TARGET_KIND_MEMORY, 0), else_=1),
                        proposals.c.created_at,
                        proposals.c.id,
                    )
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                )
            ]
            if not ids:
                return []
            conn.execute(
                sa.update(proposals)
                .where(proposals.c.id.in_(ids))
                .values(status=STATUS_EVALUATING, updated_at=sa.func.now())
            )
            return [self._get(conn, proposal_id) for proposal_id in ids]

    def finish_evaluation(self, proposal_id: str, *, status: str, conn: Connection | None = None) -> bool:
        if status not in EVALUATION_VERDICTS:
            raise ValueError(f"not_an_evaluation_verdict:{status}")
        with self._conn(conn) as c:
            result = c.execute(
                sa.update(self._proposals)
                .where(self._proposals.c.id == proposal_id, self._proposals.c.status == STATUS_EVALUATING)
                .values(status=status, updated_at=sa.func.now())
            )
            return result.rowcount == 1

    def requeue_orphaned_evaluations(self, *, updated_before: datetime) -> list[str]:
        proposals = self._proposals
        evaluations = MemoryCheckEvaluation.__table__
        running = (
            sa.select(evaluations.c.id)
            .where(evaluations.c.proposal_id == proposals.c.id, evaluations.c.status == "running")
            .exists()
        )
        with self._engine.begin() as conn:
            rows = conn.execute(
                sa.update(proposals)
                .where(
                    proposals.c.target_kind.in_(CHECKABLE_TARGET_KINDS),
                    proposals.c.status == STATUS_EVALUATING,
                    proposals.c.updated_at < updated_before,
                    ~running,
                )
                .values(status=STATUS_DRAFTED, updated_at=sa.func.now())
                .returning(proposals.c.id)
            )
            return [row[0] for row in rows]

    def check_queue(
        self,
        *,
        waiting_reason: str,
        max_evaluations: int,
        reader: MemoryReader,
        target_kinds: Collection[str] = CHECKED_TARGET_KINDS,
        uncounted_reasons: Collection[str] = (),
    ) -> list[dict]:
        reader.require_organisation()
        proposals = self._proposals
        evaluations = MemoryCheckEvaluation.__table__
        own = sa.and_(evaluations.c.proposal_id == proposals.c.id, evaluations.c.trigger != "recheck")
        latest_reason = (
            sa.select(evaluations.c.reason)
            .where(own)
            .order_by(evaluations.c.started_at.desc(), evaluations.c.id.desc())
            .limit(1)
            .scalar_subquery()
        )
        skipped = {*uncounted_reasons, waiting_reason}
        counted = (
            sa.and_(own, sa.or_(evaluations.c.reason.is_(None), evaluations.c.reason.not_in(sorted(skipped))))
            if skipped
            else own
        )
        evaluated = sa.select(sa.func.count()).select_from(evaluations).where(counted).scalar_subquery()
        unflagged = proposals.c.payload[NEEDS_PERSON_KEY].astext.is_(None)
        stmt = (
            sa.select(proposals.c.id, proposals.c.status)
            .where(
                proposals.c.target_kind.in_(list(target_kinds)),
                sa.or_(
                    proposals.c.status == STATUS_DRAFTED,
                    sa.and_(
                        proposals.c.status == STATUS_UNVERIFIED,
                        latest_reason == waiting_reason,
                        evaluated < max_evaluations,
                    ),
                ),
                unflagged,
                reader.proposal_clause(proposals),
                own_clause(proposals),
            )
            .order_by(proposals.c.created_at, proposals.c.id)
        )
        with self._engine.connect() as conn:
            return [{"id": row.id, "status": row.status} for row in conn.execute(stmt)]

    def _own_evaluations(self):
        proposals = self._proposals
        evaluations = MemoryCheckEvaluation.__table__
        edited_at = sa.cast(proposals.c.payload[STATEMENT_EDITED_AT_KEY].astext, evaluations.c.started_at.type)
        return evaluations, sa.and_(
            evaluations.c.proposal_id == proposals.c.id,
            evaluations.c.trigger != "recheck",
            sa.or_(edited_at.is_(None), evaluations.c.started_at > edited_at),
        )

    def budget_waiting(self, *, waiting_reason: str, reader: MemoryReader, target_kinds: Collection[str]) -> list[dict]:
        reader.require_organisation()
        proposals = self._proposals
        evaluations, own = self._own_evaluations()

        def latest(column):
            return (
                sa.select(column)
                .where(own)
                .order_by(evaluations.c.started_at.desc(), evaluations.c.id.desc())
                .limit(1)
                .correlate(proposals)
                .scalar_subquery()
            )

        waiting = sa.and_(own, evaluations.c.reason == waiting_reason)
        counted = (
            sa.select(sa.func.count())
            .select_from(evaluations)
            .where(own, sa.or_(evaluations.c.reason.is_(None), evaluations.c.reason != waiting_reason))
            .correlate(proposals)
            .scalar_subquery()
        )
        days = (
            sa.select(
                sa.func.count(
                    sa.distinct(sa.func.date_trunc("day", sa.func.timezone("UTC", evaluations.c.finished_at)))
                )
            )
            .select_from(evaluations)
            .where(waiting)
            .correlate(proposals)
            .scalar_subquery()
        )
        finished = latest(evaluations.c.finished_at)
        stmt = (
            sa.select(
                proposals.c.id,
                finished.label("finished_at"),
                counted.label("counted"),
                days.label("budget_days"),
            )
            .where(
                proposals.c.target_kind.in_(list(target_kinds)),
                proposals.c.status == STATUS_UNVERIFIED,
                latest(evaluations.c.reason) == waiting_reason,
                proposals.c.payload[NEEDS_PERSON_KEY].astext.is_(None),
                reader.proposal_clause(proposals),
            )
            .order_by(finished.nulls_first(), proposals.c.id)
        )
        with self._engine.connect() as conn:
            return [dict(row._mapping) for row in conn.execute(stmt)]

    def unchecked_open(
        self,
        *,
        idle_before: datetime,
        no_checks_reason: str,
        reader: MemoryReader,
        target_kinds: Collection[str],
    ) -> list[dict]:
        reader.require_organisation()
        proposals = self._proposals
        evaluations, own = self._own_evaluations()
        latest_reason = (
            sa.select(evaluations.c.reason)
            .where(own)
            .order_by(evaluations.c.started_at.desc(), evaluations.c.id.desc())
            .limit(1)
            .correlate(proposals)
            .scalar_subquery()
        )
        stmt = (
            sa.select(proposals)
            .where(
                proposals.c.target_kind.in_(list(target_kinds)),
                proposals.c.status.in_((STATUS_UNVERIFIED, STATUS_VERIFIED)),
                sa.or_(
                    ~sa.select(evaluations.c.id).where(own).correlate(proposals).exists(),
                    sa.and_(
                        proposals.c.payload[CHECKS_REQUEUED_KEY].astext.is_not(None),
                        latest_reason == no_checks_reason,
                    ),
                ),
                proposals.c.payload[NEEDS_PERSON_KEY].astext.is_(None),
                proposals.c.updated_at < idle_before,
                reader.proposal_clause(proposals),
            )
            .order_by(proposals.c.updated_at, proposals.c.id)
        )
        with self._engine.connect() as conn:
            return [dict(row._mapping) for row in conn.execute(stmt)]

    def open_review_rows(self, *, target_kinds: Collection[str], reader: MemoryReader) -> list[dict]:
        reader.require_organisation()
        proposals = self._proposals
        evaluations = MemoryCheckEvaluation.__table__
        stmt = sa.select(
            proposals.c.id,
            proposals.c.target_kind,
            proposals.c.status,
            proposals.c.created_at,
            proposals.c.updated_at,
            proposals.c.payload[NEEDS_PERSON_KEY].astext.label("needs_person"),
            self._check_kind().label("check_kind"),
            self._latest_check(evaluations.c.reason).label("reason"),
            self._latest_check(evaluations.c.finished_at).label("finished_at"),
        ).where(
            proposals.c.target_kind.in_(list(target_kinds)),
            proposals.c.status.in_(OPEN_STATUSES),
            reader.proposal_clause(proposals),
        )
        with self._engine.connect() as conn:
            return [dict(row._mapping) for row in conn.execute(stmt)]

    def requeue_for_evaluation(
        self,
        proposal_id: str,
        *,
        statuses: Sequence[str] = (STATUS_EVALUATING, STATUS_UNVERIFIED, STATUS_VERIFIED),
        target_kinds: Collection[str] = CHECKED_TARGET_KINDS,
        conn: Connection | None = None,
    ) -> bool:
        with self._conn(conn) as c:
            result = c.execute(
                sa.update(self._proposals)
                .where(
                    self._proposals.c.id == proposal_id,
                    self._proposals.c.target_kind.in_(list(target_kinds)),
                    self._proposals.c.status.in_(list(statuses)),
                )
                .values(
                    status=STATUS_DRAFTED,
                    payload=self._proposals.c.payload.op("-")(NEEDS_PERSON_KEY),
                    updated_at=sa.func.now(),
                )
            )
            return result.rowcount == 1

    def open_with_payload_value(self, *, target_kind: str, key: str, value: str, reader: MemoryReader) -> list[dict]:
        reader.require_organisation()
        proposals = self._proposals
        stmt = sa.select(proposals).where(
            proposals.c.target_kind == target_kind,
            proposals.c.status.in_(OPEN_STATUSES),
            proposals.c.payload[key].astext == value,
            reader.proposal_clause(proposals),
        )
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]

    def disputed_item_ids(self, *, reader: MemoryReader) -> frozenset[str]:
        reader.require_organisation()
        proposals = self._proposals
        conflicts = proposals.c.payload["conflict_item_ids"]
        is_array = sa.func.jsonb_typeof(conflicts) == "array"
        conflict_count = sa.case((is_array, sa.func.jsonb_array_length(conflicts)), else_=0)
        stmt = sa.select(proposals.c.action, proposals.c.target_id, conflicts).where(
            proposals.c.target_kind == TARGET_KIND_MEMORY,
            proposals.c.status.in_(OPEN_STATUSES),
            sa.or_(proposals.c.action == "resolve_conflict", conflict_count > 0),
            visible(proposals),
        )
        disputed: set[str] = set()
        with self._engine.connect() as conn:
            for action, target_id, conflict_ids in conn.execute(stmt):
                if action == "resolve_conflict" and target_id:
                    disputed.add(target_id)
                if isinstance(conflict_ids, list):
                    disputed.update(str(i) for i in conflict_ids if i)
        return frozenset(disputed)

    def open_for_item(self, item_id: str, *, reader: MemoryReader) -> list[dict]:
        reader.require_organisation()
        proposals = self._proposals
        stmt = (
            sa.select(proposals)
            .where(
                proposals.c.target_kind == TARGET_KIND_MEMORY,
                proposals.c.status.in_(OPEN_STATUSES),
                sa.or_(
                    proposals.c.target_id == item_id,
                    proposals.c.payload["conflict_item_ids"].contains([item_id]),
                ),
                reader.proposal_clause(proposals),
            )
            .order_by(proposals.c.created_at, proposals.c.id)
        )
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]

    def reviewed_by_person(self, item_id: str, *, not_decided_by: str, reader: MemoryReader) -> bool:
        reader.require_organisation()
        proposals = self._proposals
        listed = proposals.c.payload.op("->", return_type=JSONB)(sa.literal("conflict_item_ids"))
        names_conflicts = (
            sa.case((sa.func.jsonb_typeof(listed) == "array", sa.func.jsonb_array_length(listed)), else_=0) > 0
        )
        reviewed = (
            proposals.c.target_kind == TARGET_KIND_MEMORY,
            proposals.c.status.in_((STATUS_APPLIED, STATUS_REJECTED)),
            sa.func.coalesce(proposals.c.policy_decision, "review") == "review",
            proposals.c.decided_by.is_not(None),
            proposals.c.decided_by != not_decided_by,
            reader.proposal_clause(proposals),
        )
        targeted = sa.exists().where(
            *reviewed,
            proposals.c.target_id == item_id,
            sa.or_(proposals.c.action == "resolve_conflict", names_conflicts),
        )
        named = sa.exists().where(*reviewed, listed.contains([item_id]))
        stmt = sa.select(sa.or_(targeted, named))
        with self._engine.connect() as conn:
            return bool(conn.execute(stmt).scalar())

    def open_for_targets(self, target_ids: Sequence[str], *, reader: MemoryReader) -> list[dict]:
        reader.require_organisation()
        wanted = list(dict.fromkeys(target_ids))
        if not wanted:
            return []
        proposals = self._proposals
        stmt = (
            sa.select(proposals)
            .where(
                proposals.c.target_kind == TARGET_KIND_MEMORY,
                proposals.c.status.in_(OPEN_STATUSES),
                proposals.c.target_id.in_(wanted),
                reader.proposal_clause(proposals),
            )
            .order_by(proposals.c.created_at, proposals.c.id)
        )
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]

    def by_ids(self, proposal_ids: Sequence[str], *, reader: MemoryReader) -> list[dict]:
        wanted = [pid for pid in dict.fromkeys(proposal_ids) if pid]
        if not wanted:
            return []
        proposals = self._proposals
        stmt = (
            sa.select(proposals)
            .where(
                proposals.c.id.in_(wanted),
                proposals.c.target_kind != TARGET_KIND_DATA_REQUEST,
                reader.proposal_clause(proposals),
            )
            .order_by(proposals.c.created_at, proposals.c.id)
        )
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]

    def decided_since(self, since: datetime, *, status: str, limit: int, reader: MemoryReader) -> list[dict]:
        proposals = self._proposals
        stmt = (
            sa.select(proposals)
            .where(
                proposals.c.target_kind == TARGET_KIND_MEMORY,
                proposals.c.status == status,
                proposals.c.decided_at >= since,
                reader.proposal_clause(proposals),
            )
            .order_by(proposals.c.decided_at.desc(), proposals.c.id)
            .limit(limit)
        )
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]

    def open_for_target_kind(self, target_kind: str, *, reader: MemoryReader) -> list[dict]:
        reader.require_organisation()
        proposals = self._proposals
        stmt = sa.select(proposals).where(
            proposals.c.target_kind == target_kind,
            proposals.c.status.in_(OPEN_STATUSES),
            reader.proposal_clause(proposals),
            own_clause(proposals),
        )
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]

    def mark_questions_checked(self, proposal_id: str, at: datetime, *, examined_at: datetime | None = None) -> bool:
        proposals = self._proposals
        marks = {QUESTIONS_CHECKED_KEY: at, QUESTIONS_EXAMINED_KEY: examined_at or at}
        payload = proposals.c.payload.op("||")(
            sa.func.jsonb_build_object(
                *(part for key, moment in marks.items() for part in (key, sa.literal(moment.isoformat(), sa.Text)))
            )
        )
        stmt = sa.update(proposals).where(proposals.c.id == proposal_id).values(payload=payload)
        with self._conn(None) as c:
            return (c.execute(stmt).rowcount or 0) == 1

    def mark_definitions_judged(self, proposal_id: str, definition_ids: Sequence[str]) -> bool:
        if not definition_ids:
            return False
        proposals = self._proposals
        held = sa.func.coalesce(proposals.c.payload.op("->")(DEFINITIONS_JUDGED_KEY), sa.text("'[]'::jsonb"))
        added = sa.cast(sa.literal(json.dumps(list(dict.fromkeys(definition_ids))), sa.Text), JSONB)
        payload = proposals.c.payload.op("||")(sa.func.jsonb_build_object(DEFINITIONS_JUDGED_KEY, held.op("||")(added)))
        stmt = sa.update(ImprovementProposal).where(proposals.c.id == proposal_id).values(payload=payload)
        with self._conn(None) as c:
            return (c.execute(stmt).rowcount or 0) == 1

    def retarget(self, proposal_id: str, *, target_id: str, payload: dict[str, Any], conn: Connection) -> None:
        proposals = self._proposals
        conn.execute(
            sa.update(proposals)
            .where(proposals.c.id == proposal_id, proposals.c.status.in_(OPEN_STATUSES))
            .values(target_id=target_id, payload=payload, updated_at=sa.func.now())
        )

    def set_payload_value(self, proposal_id: str, key: str, value: Any, *, conn: Connection | None = None) -> bool:
        proposals = self._proposals
        payload = (
            proposals.c.payload.op("-")(key)
            if value is None
            else proposals.c.payload.op("||")(
                sa.func.jsonb_build_object(key, sa.cast(sa.literal(json.dumps(value), sa.Text), JSONB))
            )
        )
        stmt = (
            sa.update(proposals)
            .where(proposals.c.id == proposal_id, proposals.c.status.in_(OPEN_STATUSES))
            .values(payload=payload, updated_at=sa.func.now())
        )
        with self._conn(conn) as c:
            return (c.execute(stmt).rowcount or 0) == 1

    def add_cosign(self, proposal_id: str, domain_id: str, entry: dict[str, str], *, statement: str) -> bool:
        proposals = self._proposals
        empty = sa.cast(sa.literal("{}", sa.Text), JSONB)
        signed = sa.func.jsonb_build_object(domain_id, sa.cast(sa.literal(json.dumps(entry), sa.Text), JSONB))
        cosigns = sa.func.coalesce(proposals.c.payload["cosigns"], empty).op("||")(signed)
        names_domain = sa.cast(sa.literal(json.dumps([domain_id]), sa.Text), JSONB)
        stmt = (
            sa.update(proposals)
            .where(
                proposals.c.id == proposal_id,
                proposals.c.status.in_(OPEN_STATUSES),
                sa.func.coalesce(proposals.c.payload["statement"].astext, "") == statement,
                proposals.c.payload["domain_ids"].op("@>")(names_domain),
            )
            .values(
                payload=proposals.c.payload.op("||")(sa.func.jsonb_build_object("cosigns", cosigns)),
                updated_at=sa.func.now(),
            )
        )
        with self._engine.begin() as conn:
            return (conn.execute(stmt).rowcount or 0) == 1

    def judgement_since(self, since: datetime, *, reader: MemoryReader) -> list[dict]:
        reader.require_organisation()
        with self._engine.connect() as conn:
            rows = [dict(r._mapping) for r in conn.execute(_JUDGEMENT, with_run({"since": since}))]
        counts = ("approved_as_is", "approved_edited", "rejected", "open")
        return [
            {"signal_kind": r["signal_kind"], **{c: int(r[c]) for c in (*counts, "approved_auto", "rejected_auto")}}
            for r in rows
            if any(r[c] for c in counts)
        ]

    def unbacked_evidence(self, *, limit: int, reader: MemoryReader) -> dict[str, Any]:
        reader.require_organisation()
        params = with_run({"group_scope": GROUP_SCOPE_SQL})
        with self._engine.connect() as conn:
            count = int(conn.execute(_UNBACKED_COUNT, params).scalar_one())
            rows = [dict(r._mapping) for r in conn.execute(_UNBACKED_LIST, {**params, "limit": limit})]
            kept = int(conn.execute(_KEPT_BY_QUOTE_COUNT, params).scalar_one())
        return {"count": count, "proposals": rows, "kept_by_quote": kept}

    def applied_between(
        self, *, since: datetime, until: datetime, limit: int, reader: MemoryReader
    ) -> list[dict[str, Any]]:
        reader.require_organisation()
        with self._engine.connect() as conn:
            rows = conn.execute(_APPLIED_BETWEEN, with_run({"since": since, "until": until, "limit": limit}))
            return [dict(r._mapping) for r in rows]

    def impact_counts(self, *, since: datetime, until: datetime, reader: MemoryReader) -> dict[str, int]:
        reader.require_organisation()
        with self._engine.connect() as conn:
            row = conn.execute(
                _IMPACT, with_run({"since": since, "until": until, "group_scope": GROUP_SCOPE_SQL})
            ).one()
        return {key: int(value or 0) for key, value in row._mapping.items()}

    def capability_evidence(
        self,
        *,
        since: datetime,
        limit: int,
        reader: MemoryReader,
        holder_id: str | None = None,
        receiver_id: str | None = None,
    ) -> list[dict[str, Any]]:
        from src.repositories.capability_evidence_pg import live_person_sql

        p, e = self._proposals, self._evidence
        conditions = [
            p.c.target_kind == "memory",
            p.c.status == "applied",
            p.c.decided_at >= since,
            p.c.decided_by.is_not(None),
            e.c.confirmed_by_user.is_(True),
            e.c.withdrawn_at.is_(None),
            e.c.user_id.is_not(None),
            e.c.user_id != p.c.decided_by,
            visible(e),
            sa.text(live_person_sql("improvement_proposals.decided_by")),
            reader.proposal_clause(p),
        ]
        if holder_id is not None:
            conditions.append(e.c.user_id == holder_id)
        if receiver_id is not None:
            conditions.append(p.c.decided_by == receiver_id)
        stmt = (
            sa.select(
                p.c.id.label("ref"),
                e.c.user_id.label("holder_id"),
                p.c.decided_by.label("receiver_user_id"),
                p.c.decided_at.label("occurred_at"),
            )
            .distinct()
            .select_from(p.join(e, e.c.proposal_id == p.c.id))
            .where(*conditions)
            .order_by(p.c.decided_at.desc(), p.c.id)
            .limit(max(1, int(limit)))
        )
        with self._engine.connect() as conn:
            rows = conn.execute(stmt).mappings().all()
        return [dict(r) for r in rows]
