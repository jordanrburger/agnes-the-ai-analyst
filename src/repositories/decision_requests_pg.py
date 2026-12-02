from __future__ import annotations

import hashlib
import secrets
from collections.abc import Callable, Iterable, Sequence
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError

from src.brain_testing.visibility import visible
from src.models.company_decisions import CompanyDecision, DecisionRequest, DecisionRequestVote
from src.repositories.memory_open_questions_pg import question_key_sql

DRAFT = "draft"
OPEN = "open"
DECIDED = "decided"
DECLINED = "declined"
WITHDRAWN = "withdrawn"
STATUSES = (DRAFT, OPEN, DECIDED, DECLINED, WITHDRAWN)
CLOSED_STATUSES = (DECIDED, DECLINED, WITHDRAWN)
ORIGIN_OPEN_QUESTION = "open_question"
ORIGIN_PERSON = "person"
ORIGIN_AGENT = "agent"
ORIGIN_DECISION_REVIEW = "decision_review"
ORIGIN_MEMORY_CONFLICT = "memory_conflict"
VIAS = ("web", "cli", "mcp", "chat")
TEXT_FIELDS = frozenset({"context", "readings"})
CONTEXT_MAX = 4000
SCOPES = ("mine", "routed", "all")
_FILE_RETRIES = 3

QuestionUpsert = Callable[[Connection, str], None]


class RequestStateError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def new_request_id() -> str:
    return "drq_" + secrets.token_hex(8)


def question_id_for(question_key: str) -> str:
    return hashlib.sha256(question_key.encode("utf-8")).hexdigest()[:16]


class DecisionRequestsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._t = DecisionRequest.__table__
        self._votes = DecisionRequestVote.__table__
        self._decisions = CompanyDecision.__table__

    def _one(self, conn: Connection, request_id: str, *, lock: bool = False) -> dict[str, Any] | None:
        stmt = sa.select(self._t).where(self._t.c.id == request_id, visible(self._t))
        if lock:
            stmt = stmt.with_for_update()
        row = conn.execute(stmt).mappings().first()
        return dict(row) if row else None

    def _require(self, conn: Connection, request_id: str, status: str) -> dict[str, Any]:
        row = self._one(conn, request_id, lock=True)
        if row is None:
            raise RequestStateError("request_not_found")
        if row["status"] != status:
            raise RequestStateError("not_a_draft" if status == DRAFT else "not_open")
        return row

    def _update(self, conn: Connection, request_id: str, **values: Any) -> dict[str, Any]:
        stmt = (
            sa.update(self._t)
            .where(self._t.c.id == request_id)
            .values(updated_at=sa.func.now(), **values)
            .returning(*self._t.c)
        )
        return dict(conn.execute(stmt).mappings().one())

    def _vote(self, conn: Connection, request_id: str, user_id: str, via: str) -> bool:
        stmt = (
            pg_insert(self._votes)
            .values(request_id=request_id, user_id=user_id, via=via)
            .on_conflict_do_nothing(index_elements=[self._votes.c.request_id, self._votes.c.user_id])
            .returning(self._votes.c.user_id)
        )
        return conn.execute(stmt).first() is not None

    def _open_for_key(self, conn: Connection, question_key: str) -> dict[str, Any] | None:
        stmt = (
            sa.select(self._t)
            .where(self._t.c.question_key == question_key, self._t.c.status == OPEN, visible(self._t))
            .with_for_update()
        )
        row = conn.execute(stmt).mappings().first()
        return dict(row) if row else None

    def question_key(self, question: str) -> str:
        with self._engine.connect() as conn:
            return str(
                conn.execute(sa.text(f"SELECT {question_key_sql('CAST(:q AS text)')}"), {"q": question}).scalar()
            )

    def get(self, request_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return self._one(conn, request_id)

    def memory_conflicts(
        self,
        *,
        statuses: Sequence[str],
        since: datetime | None,
        limit: int,
        until: datetime | None = None,
        by_settled: bool = False,
    ) -> list[dict[str, Any]]:
        t = self._t
        settled = sa.func.coalesce(t.c.decided_at, t.c.closed_at, t.c.updated_at)
        moment = settled if by_settled else t.c.requested_at
        stmt = sa.select(t).where(t.c.origin == ORIGIN_MEMORY_CONFLICT, t.c.status.in_(list(statuses)), visible(t))
        if since is not None:
            stmt = stmt.where(settled >= since)
        if until is not None:
            stmt = stmt.where(moment <= until)
        stmt = stmt.order_by(moment.desc(), t.c.id).limit(limit)
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]

    def find_open_for_key(self, question_key: str) -> dict[str, Any] | None:
        stmt = sa.select(self._t).where(
            self._t.c.question_key == question_key, self._t.c.status == OPEN, visible(self._t)
        )
        with self._engine.connect() as conn:
            row = conn.execute(stmt).mappings().first()
            return dict(row) if row else None

    def voters(self, request_id: str) -> list[str]:
        stmt = (
            sa.select(self._votes.c.user_id)
            .where(self._votes.c.request_id == request_id, visible(self._votes))
            .order_by(self._votes.c.created_at, self._votes.c.user_id)
        )
        with self._engine.connect() as conn:
            return [r[0] for r in conn.execute(stmt)]

    def vote_counts(self, request_ids: Iterable[str]) -> dict[str, int]:
        ids = list(dict.fromkeys(request_ids))
        if not ids:
            return {}
        stmt = (
            sa.select(self._votes.c.request_id, sa.func.count())
            .where(self._votes.c.request_id.in_(ids), visible(self._votes))
            .group_by(self._votes.c.request_id)
        )
        with self._engine.connect() as conn:
            return {request_id: int(count) for request_id, count in conn.execute(stmt)}

    def voted_by(self, request_ids: Iterable[str], user_id: str) -> set[str]:
        ids = list(dict.fromkeys(request_ids))
        if not ids or not user_id:
            return set()
        stmt = sa.select(self._votes.c.request_id).where(
            self._votes.c.request_id.in_(ids), self._votes.c.user_id == user_id, visible(self._votes)
        )
        with self._engine.connect() as conn:
            return {r[0] for r in conn.execute(stmt)}

    def _file_once(self, conn: Connection, row: dict[str, Any]) -> tuple[dict[str, Any], bool, bool] | None:
        requester = row["requested_by"]
        inserted = conn.execute(
            pg_insert(self._t)
            .values(**{**row, "status": OPEN, "confirmed_at": sa.func.now()})
            .on_conflict_do_nothing(index_elements=[self._t.c.question_key], index_where=sa.text("status = 'open'"))
            .returning(*self._t.c)
        ).first()
        if inserted is not None:
            created = dict(inserted._mapping)
            if requester is not None:
                self._vote(conn, created["id"], requester, row["requested_via"])
            return created, True, True
        existing = self._open_for_key(conn, row["question_key"])
        if existing is None:
            return None
        voted = requester is not None and self._vote(conn, existing["id"], requester, row["requested_via"])
        return existing, False, voted

    def file_open(self, row: dict[str, Any]) -> tuple[dict[str, Any], bool, bool]:
        for _ in range(_FILE_RETRIES):
            with self._engine.begin() as conn:
                filed = self._file_once(conn, row)
            if filed is not None:
                return filed
        raise RequestStateError("filing_did_not_settle")

    def file_open_within(self, conn: Connection, row: dict[str, Any]) -> tuple[dict[str, Any], bool, bool]:
        filed = self._file_once(conn, row)
        if filed is None:
            raise RequestStateError("filing_did_not_settle")
        return filed

    def insert_draft(self, row: dict[str, Any]) -> dict[str, Any]:
        with self._engine.begin() as conn:
            return dict(
                conn.execute(sa.insert(self._t).values(**{**row, "status": DRAFT}).returning(*self._t.c)).one()._mapping
            )

    def confirm_draft(self, request_id: str, user_id: str, via: str) -> tuple[dict[str, Any], bool, bool]:
        for _ in range(_FILE_RETRIES):
            try:
                with self._engine.begin() as conn:
                    draft = self._require(conn, request_id, DRAFT)
                    if draft["requested_by"] != user_id:
                        raise RequestStateError("not_the_requester")
                    existing = self._open_for_key(conn, draft["question_key"])
                    if existing is not None:
                        voted = self._vote(conn, existing["id"], user_id, via)
                        conn.execute(sa.delete(self._t).where(self._t.c.id == request_id))
                        return existing, True, voted
                    opened = self._update(conn, request_id, status=OPEN, confirmed_at=sa.func.now())
                    self._vote(conn, request_id, user_id, via)
                    return opened, False, True
            except IntegrityError:
                continue
        raise RequestStateError("filing_did_not_settle")

    def vote(self, request_id: str, user_id: str, via: str) -> tuple[dict[str, Any], bool]:
        with self._engine.begin() as conn:
            row = self._require(conn, request_id, OPEN)
            return row, self._vote(conn, request_id, user_id, via)

    def list_for(
        self,
        *,
        scope: str,
        user_id: str | None,
        owned_domain_ids: set[str] | None,
        statuses: Sequence[str],
        domain_id: str | None,
        q: str | None,
        limit: int,
        offset: int,
        reach_domain_ids: Iterable[str] | None = None,
        reach_domainless: bool = True,
        requester_unrestricted: bool = True,
        passed_first: bool = False,
    ) -> list[dict[str, Any]]:
        t = self._t
        stmt = sa.select(t).where(t.c.status.in_(list(statuses)), visible(t))
        if domain_id is not None:
            stmt = stmt.where(t.c.domain_id == domain_id)
        for term in (q or "").split():
            escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            stmt = stmt.where(t.c.question.ilike(f"%{escaped}%", escape="\\"))
        if scope == "mine":
            if not user_id:
                return []
            voted = sa.select(self._votes.c.request_id).where(self._votes.c.user_id == user_id, visible(self._votes))
            reach = self._reach(reach_domain_ids, reach_domainless)
            own = t.c.requested_by == user_id
            stmt = stmt.where(
                sa.or_(
                    own if requester_unrestricted else sa.and_(own, reach),
                    sa.and_(t.c.status != DRAFT, t.c.id.in_(voted), reach),
                )
            )
        else:
            stmt = stmt.where(t.c.status != DRAFT)
            if scope == "routed" and owned_domain_ids is not None:
                if not owned_domain_ids:
                    return []
                stmt = stmt.where(t.c.domain_id.in_(sorted(owned_domain_ids)))
            elif scope == "all" and owned_domain_ids is not None:
                return []
        order = [t.c.requested_at.desc(), t.c.id]
        if scope == "routed" and passed_first:
            order.insert(0, t.c.passed_at.is_(None))
        stmt = stmt.order_by(*order).limit(limit).offset(offset)
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]

    def _reach(self, domain_ids: Iterable[str] | None, domainless: bool) -> sa.ColumnElement[bool]:
        t = self._t
        in_domain = sa.true() if domain_ids is None else t.c.domain_id.in_(sorted(domain_ids))
        return sa.or_(
            sa.and_(t.c.domain_id.is_(None), sa.literal(domainless)), sa.and_(t.c.domain_id.is_not(None), in_domain)
        )

    def update_text(self, request_id: str, fields: dict[str, Any]) -> dict[str, Any]:
        values = {k: v for k, v in fields.items() if k in TEXT_FIELDS}
        with self._engine.begin() as conn:
            row = self._require(conn, request_id, OPEN)
            return self._update(conn, request_id, **values) if values else row

    def hand_off(self, request_id: str, *, domain_id: str, user_id: str, reason: str) -> tuple[dict[str, Any], bool]:
        with self._engine.begin() as conn:
            request = self._require(conn, request_id, OPEN)
            values: dict[str, Any] = {}
            moved = request["domain_id"] is None
            if moved:
                if request["pending_decision_id"] is not None:
                    raise RequestStateError("decision_pending")
                values["domain_id"] = domain_id
            elif request["domain_id"] != domain_id:
                raise RequestStateError("request_routed_elsewhere")
            context = request["context"] or ""
            if reason not in context:
                values["context"] = (f"{context}\n\n{reason}" if context else reason)[:CONTEXT_MAX]
            if request["passed_at"] is None:
                values.update(passed_by=user_id, passed_at=sa.func.now())
            return (self._update(conn, request_id, **values) if values else request), moved

    def passed_question_keys(self) -> set[str]:
        t = self._t
        stmt = sa.select(t.c.question_key).where(
            t.c.status == OPEN, t.c.origin == ORIGIN_OPEN_QUESTION, t.c.passed_at.is_not(None), visible(t)
        )
        with self._engine.connect() as conn:
            return {str(k) for k in conn.execute(stmt).scalars()}

    def move(self, request_id: str, domain_id: str | None) -> dict[str, Any]:
        with self._engine.begin() as conn:
            request = self._require(conn, request_id, OPEN)
            if request["pending_decision_id"] is not None:
                raise RequestStateError("decision_pending")
            return self._update(conn, request_id, domain_id=domain_id)

    def decide(
        self,
        request_id: str,
        *,
        decision_row: dict[str, Any] | None,
        link_decision_id: str | None,
        actor_id: str,
        upsert_question: QuestionUpsert,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        with self._engine.begin() as conn:
            request = self._require(conn, request_id, OPEN)
            if request["pending_decision_id"] is not None:
                raise RequestStateError("decision_pending")
            if decision_row is not None:
                decision = dict(
                    conn.execute(sa.insert(self._decisions).values(**decision_row).returning(*self._decisions.c))
                    .one()
                    ._mapping
                )
                if decision["status"] != "active":
                    updated = self._update(conn, request_id, pending_decision_id=decision["id"])
                    return updated, decision
            else:
                found = (
                    conn.execute(
                        sa.select(self._decisions)
                        .where(self._decisions.c.id == link_decision_id, visible(self._decisions))
                        .with_for_update()
                    )
                    .mappings()
                    .first()
                )
                if found is None:
                    raise RequestStateError("decision_not_found")
                decision = dict(found)
                if decision["status"] != "active":
                    raise RequestStateError("decision_not_active")
            closed = self._close_decided(
                conn, request, decision["id"], linked_by=actor_id if decision_row is None else None
            )
            upsert_question(conn, decision["id"])
            return closed, decision

    def _close_decided(
        self, conn: Connection, request: dict[str, Any], decision_id: str, *, linked_by: str | None
    ) -> dict[str, Any]:
        return self._update(
            conn,
            request["id"],
            status=DECIDED,
            decision_id=decision_id,
            decided_at=sa.func.now(),
            linked_by=linked_by,
            pending_decision_id=None,
        )

    def close_for_confirmed(
        self, conn: Connection, decision: dict[str, Any], upsert_question: QuestionUpsert
    ) -> dict[str, Any] | None:
        stmt = (
            sa.select(self._t)
            .where(self._t.c.pending_decision_id == decision["id"], self._t.c.status == OPEN, visible(self._t))
            .with_for_update()
        )
        found = conn.execute(stmt).mappings().first()
        if found is None:
            return None
        closed = self._close_decided(conn, dict(found), decision["id"], linked_by=None)
        upsert_question(conn, decision["id"])
        return closed

    def clear_pending(self, conn: Connection, decision_id: str) -> dict[str, Any] | None:
        stmt = (
            sa.update(self._t)
            .where(self._t.c.pending_decision_id == decision_id, self._t.c.status == OPEN)
            .values(pending_decision_id=None, updated_at=sa.func.now())
            .returning(*self._t.c)
        )
        row = conn.execute(stmt).mappings().first()
        return dict(row) if row else None

    def close(self, request_id: str, *, status: str, actor_id: str, note: str) -> dict[str, Any]:
        if status not in (DECLINED, WITHDRAWN):
            raise ValueError(f"unknown_close_status:{status}")
        with self._engine.begin() as conn:
            request = self._require(conn, request_id, OPEN)
            if request["pending_decision_id"] is not None:
                raise RequestStateError("decision_pending")
            return self._update(
                conn, request_id, status=status, closed_by=actor_id, closed_at=sa.func.now(), close_note=note
            )

    def lock_memory_conflict(self, conn: Connection, proposal_id: str) -> None:
        conn.execute(
            sa.select(self._t.c.id)
            .where(
                self._t.c.origin == ORIGIN_MEMORY_CONFLICT,
                self._t.c.origin_ref == proposal_id,
                self._t.c.status == OPEN,
                visible(self._t),
            )
            .with_for_update()
        )

    def memory_conflict_for(self, proposal_id: str) -> dict[str, Any] | None:
        stmt = (
            sa.select(self._t)
            .where(self._t.c.origin == ORIGIN_MEMORY_CONFLICT, self._t.c.origin_ref == proposal_id, visible(self._t))
            .order_by(sa.case((self._t.c.status == OPEN, 0), else_=1), self._t.c.created_at.desc())
            .limit(1)
        )
        with self._engine.connect() as conn:
            row = conn.execute(stmt).mappings().first()
            return dict(row) if row else None

    def close_memory_conflict(
        self, conn: Connection, proposal_id: str, *, actor_id: str | None, note: str
    ) -> dict[str, Any] | None:
        stmt = (
            sa.update(self._t)
            .where(
                self._t.c.origin == ORIGIN_MEMORY_CONFLICT,
                self._t.c.origin_ref == proposal_id,
                self._t.c.status == OPEN,
            )
            .values(
                status=WITHDRAWN,
                closed_by=actor_id,
                closed_at=sa.func.now(),
                close_note=note,
                pending_decision_id=None,
                updated_at=sa.func.now(),
            )
            .returning(*self._t.c)
        )
        row = conn.execute(stmt).mappings().first()
        return dict(row) if row else None

    def delete_draft(self, request_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(sa.delete(self._t).where(self._t.c.id == request_id, self._t.c.status == DRAFT))
            return result.rowcount == 1
