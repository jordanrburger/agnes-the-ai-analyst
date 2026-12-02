from __future__ import annotations

import secrets
from collections.abc import Callable, Iterable, Sequence
from datetime import date, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.brain_testing.visibility import visible
from src.models.company_decisions import CompanyDecision
from src.models.knowledge import MemoryDomain

PENDING = "pending"
ACTIVE = "active"
SUPERSEDED = "superseded"
RETIRED = "retired"
REJECTED = "rejected"
STATUSES = (PENDING, ACTIVE, SUPERSEDED, RETIRED, REJECTED)
EDITABLE_FIELDS = frozenset({"title", "rationale", "review_by"})


class DecisionStateError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def new_decision_id() -> str:
    return "dec_" + secrets.token_hex(8)


def _like(q: str) -> str:
    escaped = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


class CompanyDecisionsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._t = CompanyDecision.__table__

    def _one(self, conn: Connection, decision_id: str, *, lock: bool = False) -> dict[str, Any] | None:
        stmt = sa.select(self._t).where(self._t.c.id == decision_id, visible(self._t))
        if lock:
            stmt = stmt.with_for_update()
        row = conn.execute(stmt).mappings().first()
        return dict(row) if row else None

    def _require(self, conn: Connection, decision_id: str, status: str) -> dict[str, Any]:
        row = self._one(conn, decision_id, lock=True)
        if row is None:
            raise DecisionStateError("decision_not_found")
        if row["status"] != status:
            raise DecisionStateError("not_pending" if status == PENDING else "not_active")
        return row

    def _update(self, conn: Connection, decision_id: str, **values: Any) -> dict[str, Any]:
        stmt = (
            sa.update(self._t)
            .where(self._t.c.id == decision_id)
            .values(updated_at=sa.func.now(), **values)
            .returning(*self._t.c)
        )
        return dict(conn.execute(stmt).mappings().one())

    def _insert(self, conn: Connection, row: dict[str, Any]) -> dict[str, Any]:
        return dict(conn.execute(sa.insert(self._t).values(**row).returning(*self._t.c)).mappings().one())

    def _reject_pending_successors(self, conn: Connection, predecessor_id: str, note: str) -> list[dict[str, Any]]:
        stmt = (
            sa.update(self._t)
            .where(self._t.c.supersedes_id == predecessor_id, self._t.c.status == PENDING)
            .values(status=REJECTED, rejected_at=sa.func.now(), reject_note=note, updated_at=sa.func.now())
            .returning(*self._t.c)
        )
        return [dict(r) for r in conn.execute(stmt).mappings()]

    def get(self, decision_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return self._one(conn, decision_id)

    def get_many(self, decision_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        ids = list(dict.fromkeys(decision_ids))
        if not ids:
            return {}
        stmt = sa.select(self._t).where(self._t.c.id.in_(ids), visible(self._t))
        with self._engine.connect() as conn:
            return {row["id"]: dict(row) for row in conn.execute(stmt).mappings()}

    def list_visible(
        self,
        *,
        statuses: Sequence[str],
        domain_id: str | None,
        q: str | None,
        limit: int,
        offset: int,
        admin: bool,
        reach_domain_ids: Iterable[str] | None,
        reach_domainless: bool,
        owned_domain_ids: Iterable[str],
        party_user_id: str | None,
        after: tuple[Any, str] | None = None,
    ) -> list[dict[str, Any]]:
        t = self._t
        stmt = sa.select(t).where(t.c.status.in_(list(statuses)), visible(t))
        if after is not None:
            after_decided_at, after_id = after
            stmt = stmt.where(
                sa.or_(
                    t.c.decided_at < after_decided_at,
                    sa.and_(t.c.decided_at == after_decided_at, t.c.id > after_id),
                )
            )
        if domain_id is not None:
            stmt = stmt.where(t.c.domain_id == domain_id)
        for term in (q or "").split():
            like = _like(term)
            stmt = stmt.where(sa.or_(t.c.title.ilike(like, escape="\\"), t.c.statement.ilike(like, escape="\\")))
        if not admin:
            reach: list[Any] = []
            if reach_domain_ids is None:
                reach.append(t.c.domain_id.is_not(None))
            else:
                reach.append(t.c.domain_id.in_(list(reach_domain_ids)))
            if reach_domainless:
                reach.append(t.c.domain_id.is_(None))
            domains = MemoryDomain.__table__
            live_domain = sa.or_(
                t.c.domain_id.is_(None),
                sa.exists().where(domains.c.id == t.c.domain_id, domains.c.deleted_at.is_(None)),
            )
            clauses = [sa.and_(t.c.status == ACTIVE, live_domain, sa.or_(*reach))]
            owned = list(owned_domain_ids)
            if owned:
                clauses.append(t.c.domain_id.in_(owned))
            if party_user_id:
                clauses.append(
                    sa.and_(
                        t.c.status.in_([PENDING, REJECTED]),
                        sa.or_(t.c.recorded_by == party_user_id, t.c.decided_by_user_id == party_user_id),
                    )
                )
            stmt = stmt.where(sa.or_(*clauses))
        stmt = stmt.order_by(t.c.decided_at.desc(), t.c.id).limit(limit).offset(offset)
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]

    def insert(
        self, row: dict[str, Any], *, then: Callable[[Connection, dict[str, Any]], None] | None = None
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            created = self._insert(conn, row)
            if then is not None:
                then(conn, created)
            return created

    def confirmed_between(self, *, since: datetime, until: datetime, limit: int) -> list[dict[str, Any]]:
        t = self._t
        stmt = (
            sa.select(t)
            .where(
                t.c.status.in_([ACTIVE, SUPERSEDED, RETIRED]),
                t.c.confirmed_at >= since,
                t.c.confirmed_at < until,
                visible(t),
            )
            .order_by(t.c.confirmed_at.desc(), t.c.id)
            .limit(limit)
        )
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]

    def insert_pending_successor(self, row: dict[str, Any]) -> dict[str, Any]:
        with self._engine.begin() as conn:
            self._require(conn, row["supersedes_id"], ACTIVE)
            taken = conn.execute(
                sa.select(self._t.c.id).where(
                    self._t.c.supersedes_id == row["supersedes_id"],
                    self._t.c.status != REJECTED,
                    visible(self._t),
                )
            ).first()
            if taken is not None:
                raise DecisionStateError("successor_exists")
            return self._insert(conn, {**row, "status": PENDING})

    def insert_superseding(
        self, row: dict[str, Any], *, then: Callable[[Connection, dict[str, Any]], None] | None = None
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        with self._engine.begin() as conn:
            predecessor_id = row["supersedes_id"]
            self._require(conn, predecessor_id, ACTIVE)
            rejected = self._reject_pending_successors(conn, predecessor_id, "predecessor superseded")
            created = self._insert(conn, {**row, "status": ACTIVE})
            self._update(conn, predecessor_id, status=SUPERSEDED, superseded_at=sa.func.now())
            if then is not None:
                then(conn, created)
            return created, rejected

    def confirm(
        self, decision_id: str, *, then: Callable[[Connection, dict[str, Any]], None] | None = None
    ) -> dict[str, Any]:
        confirmed: dict[str, Any] | None = None
        with self._engine.begin() as conn:
            unlocked = self._one(conn, decision_id)
            if unlocked is None:
                raise DecisionStateError("decision_not_found")
            predecessor_id = unlocked["supersedes_id"]
            predecessor_active = True
            if predecessor_id is not None:
                predecessor = self._one(conn, predecessor_id, lock=True)
                predecessor_active = predecessor is not None and predecessor["status"] == ACTIVE
            self._require(conn, decision_id, PENDING)
            if predecessor_active:
                confirmed = self._update(conn, decision_id, status=ACTIVE, confirmed_at=sa.func.now())
                if predecessor_id is not None:
                    self._update(conn, predecessor_id, status=SUPERSEDED, superseded_at=sa.func.now())
                if then is not None:
                    then(conn, confirmed)
            else:
                self._update(
                    conn,
                    decision_id,
                    status=REJECTED,
                    rejected_at=sa.func.now(),
                    reject_note="predecessor not active",
                )
        if confirmed is None:
            raise DecisionStateError("predecessor_not_active")
        return confirmed

    def reject(
        self,
        decision_id: str,
        *,
        actor_id: str,
        note: str,
        then: Callable[[Connection, dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            self._require(conn, decision_id, PENDING)
            rejected = self._update(
                conn, decision_id, status=REJECTED, rejected_at=sa.func.now(), rejected_by=actor_id, reject_note=note
            )
            if then is not None:
                then(conn, rejected)
            return rejected

    def retire(
        self,
        decision_id: str,
        *,
        actor_id: str,
        reason: str,
        then: Callable[[Connection, dict[str, Any]], None] | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        with self._engine.begin() as conn:
            self._require(conn, decision_id, ACTIVE)
            rejected = self._reject_pending_successors(conn, decision_id, "predecessor retired")
            retired = self._update(
                conn, decision_id, status=RETIRED, retired_at=sa.func.now(), retired_by=actor_id, retire_reason=reason
            )
            if then is not None:
                then(conn, retired)
            return retired, rejected

    def reaffirm(self, decision_id: str, *, actor_id: str, review_by: date | None) -> dict[str, Any]:
        with self._engine.begin() as conn:
            self._require(conn, decision_id, ACTIVE)
            return self._update(
                conn, decision_id, reaffirmed_at=sa.func.now(), reaffirmed_by=actor_id, review_by=review_by
            )

    def update_fields(self, decision_id: str, fields: dict[str, Any]) -> dict[str, Any]:
        values = {k: v for k, v in fields.items() if k in EDITABLE_FIELDS}
        with self._engine.begin() as conn:
            row = self._require(conn, decision_id, ACTIVE)
            if not values:
                return row
            return self._update(conn, decision_id, **values)
