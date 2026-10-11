from __future__ import annotations

import hashlib
import secrets
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection, Engine

from src.models.improvement_proposals import ImprovementProposal, ImprovementProposalEvidence
from src.models.memory_checks import MemoryCheckEvaluation

TARGET_KIND_MEMORY = "memory"
PROPOSAL_ACTIONS = ("create", "update", "retire", "resolve_conflict")
EVIDENCE_KINDS = ("signal", "legacy_item", "reviewer")
STATUS_DRAFTED = "drafted"
STATUS_EVALUATING = "evaluating"
STATUS_UNVERIFIED = "unverified"
STATUS_VERIFIED = "verified"
STATUS_REJECTED = "rejected"
STATUS_APPLIED = "applied"
OPEN_STATUSES = (STATUS_DRAFTED, STATUS_EVALUATING, STATUS_UNVERIFIED, STATUS_VERIFIED)
EVALUATION_VERDICTS = frozenset({STATUS_VERIFIED, STATUS_UNVERIFIED})
CHECKED_TARGET_KINDS = frozenset({TARGET_KIND_MEMORY})
_CHUNK = 500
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
)


def initial_status(target_kind: str) -> str:
    return STATUS_DRAFTED if target_kind in CHECKED_TARGET_KINDS else STATUS_UNVERIFIED


def _proposal_id() -> str:
    return "prop_" + secrets.token_hex(8)


def _normalised(column) -> sa.ColumnElement:
    return sa.func.lower(sa.func.trim(sa.func.regexp_replace(column, r"\s+", " ", "g")))


def normalise_statement(text: Any) -> str:
    return " ".join(str(text or "").split()).lower()


def _evidence_key(evidence: dict[str, Any]) -> str:
    parts = [
        str(evidence.get("evidence_kind") or ""),
        str(evidence.get("source") or ""),
        str(evidence.get("thread_id") or ""),
        str(evidence.get("legacy_item_id") or ""),
        normalise_statement(evidence.get("statement")),
    ]
    confirmed = evidence.get("confirmed_by_user")
    if confirmed is False:
        parts.append("unconfirmed")
    elif confirmed is True:
        parts.append("confirmed")
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:32]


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
        conn: Connection | None = None,
    ) -> dict:
        if action not in PROPOSAL_ACTIONS:
            raise ValueError(f"unknown_action:{action}")
        proposal_id = _proposal_id()
        with self._conn(conn) as c:
            c.execute(
                sa.insert(self._proposals).values(
                    id=proposal_id,
                    target_kind=target_kind,
                    action=action,
                    target_id=target_id,
                    status=initial_status(target_kind),
                    subject=subject,
                    payload=payload,
                    directive_findings=directive_findings or [],
                    created_by=created_by,
                )
            )
            self._insert_evidence(c, proposal_id, evidence)
            self._refresh_support(c, proposal_id)
            return self._get(c, proposal_id)

    def add_evidence(self, proposal_id: str, evidence: Sequence[dict], *, conn: Connection | None = None) -> int:
        with self._conn(conn) as c:
            proposal = self.lock(proposal_id, conn=c)
            if proposal is None or proposal["status"] not in OPEN_STATUSES:
                raise ValueError("proposal_not_open")
            added = self._insert_evidence(c, proposal_id, evidence)
            self._refresh_support(c, proposal_id)
            return added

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

    def handled_statements(self, *, source: str, thread_id: str, include_unconfirmed: bool = True) -> set[str]:
        evidence, proposals = self._evidence, self._proposals
        stmt = (
            sa.select(evidence.c.statement)
            .join(proposals, proposals.c.id == evidence.c.proposal_id)
            .where(
                evidence.c.source == source,
                evidence.c.thread_id == thread_id,
                proposals.c.target_kind == TARGET_KIND_MEMORY,
            )
        )
        if not include_unconfirmed:
            stmt = stmt.where(evidence.c.confirmed_by_user.is_not(False))
        with self._engine.connect() as conn:
            return {normalise_statement(row[0]) for row in conn.execute(stmt)}

    def open_proposal_with_statement(self, statement_norm: str) -> str | None:
        evidence, proposals = self._evidence, self._proposals
        stmt = (
            sa.select(evidence.c.proposal_id)
            .join(proposals, proposals.c.id == evidence.c.proposal_id)
            .where(
                _normalised(evidence.c.statement) == statement_norm,
                proposals.c.target_kind == TARGET_KIND_MEMORY,
                proposals.c.status.in_(OPEN_STATUSES),
            )
            .order_by(proposals.c.created_at, proposals.c.id)
            .limit(1)
        )
        with self._engine.connect() as conn:
            return conn.execute(stmt).scalar()

    def _evidence_rows(self, conn: Connection, proposal_id: str) -> list[dict]:
        rows = conn.execute(
            sa.select(self._evidence)
            .where(self._evidence.c.proposal_id == proposal_id)
            .order_by(self._evidence.c.created_at, self._evidence.c.id)
        )
        return [dict(r._mapping) for r in rows]

    def _get(self, conn: Connection, proposal_id: str) -> dict | None:
        row = conn.execute(sa.select(self._proposals).where(self._proposals.c.id == proposal_id)).first()
        if row is None:
            return None
        out = dict(row._mapping)
        out["evidence"] = self._evidence_rows(conn, proposal_id)
        return out

    def get(self, proposal_id: str) -> dict | None:
        with self._engine.connect() as conn:
            return self._get(conn, proposal_id)

    def list(
        self,
        *,
        target_kind: str = TARGET_KIND_MEMORY,
        status: str | None = None,
        domain_ids: Sequence[str] | None = None,
        include_unassigned: bool = True,
        limit: int | None = 50,
    ) -> list[dict]:
        proposals = self._proposals
        stmt = (
            sa.select(proposals)
            .where(proposals.c.target_kind == target_kind)
            .order_by(proposals.c.created_at.desc(), proposals.c.id)
            .limit(limit)
        )
        if status is not None:
            stmt = stmt.where(proposals.c.status == status)
        if domain_ids is not None:
            domains = proposals.c.payload["domain_ids"]
            is_array = sa.func.jsonb_typeof(domains) == "array"
            array_len = sa.case((is_array, sa.func.jsonb_array_length(domains)), else_=0)
            assigned = sa.and_(is_array, domains.has_any(sa.cast(list(domain_ids), ARRAY(sa.String))))
            unassigned = array_len == 0
            stmt = stmt.where(sa.or_(assigned, unassigned) if include_unassigned else assigned)
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]

    def lock(self, proposal_id: str, *, conn: Connection) -> dict | None:
        row = conn.execute(
            sa.select(self._proposals).where(self._proposals.c.id == proposal_id).with_for_update()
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

    def claim_for_evaluation(self, *, limit: int, proposal_ids: Sequence[str] | None = None) -> list[dict]:
        proposals = self._proposals
        select = sa.select(proposals.c.id).where(
            proposals.c.target_kind.in_(CHECKED_TARGET_KINDS), proposals.c.status == STATUS_DRAFTED
        )
        if proposal_ids is not None:
            select = select.where(proposals.c.id.in_(list(proposal_ids)))
        with self._engine.begin() as conn:
            ids = [
                row[0]
                for row in conn.execute(
                    select.order_by(proposals.c.created_at, proposals.c.id)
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
                    proposals.c.target_kind.in_(CHECKED_TARGET_KINDS),
                    proposals.c.status == STATUS_EVALUATING,
                    proposals.c.updated_at < updated_before,
                    ~running,
                )
                .values(status=STATUS_DRAFTED, updated_at=sa.func.now())
                .returning(proposals.c.id)
            )
            return [row[0] for row in rows]

    def requeue_for_evaluation(
        self,
        proposal_id: str,
        *,
        statuses: Sequence[str] = (STATUS_EVALUATING, STATUS_UNVERIFIED, STATUS_VERIFIED),
    ) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.update(self._proposals)
                .where(
                    self._proposals.c.id == proposal_id,
                    self._proposals.c.target_kind.in_(CHECKED_TARGET_KINDS),
                    self._proposals.c.status.in_(list(statuses)),
                )
                .values(status=STATUS_DRAFTED, updated_at=sa.func.now())
            )
            return result.rowcount == 1

    def open_with_payload_value(self, *, target_kind: str, key: str, value: str) -> list[dict]:
        proposals = self._proposals
        stmt = sa.select(proposals).where(
            proposals.c.target_kind == target_kind,
            proposals.c.status.in_(OPEN_STATUSES),
            proposals.c.payload[key].astext == value,
        )
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]
