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

from src.instance_mirror.gate import own_clause
from src.brain_testing.visibility import visible
from src.corporate_memory.candidates import candidate_item_id
from src.corporate_memory.check_budget import CHECK_DRAFT_PURPOSE, CHECK_WORKLOAD
from src.models.improvement_proposals import ImprovementProposal
from src.models.memory_checks import MemoryCheck, MemoryCheckAttempt, MemoryCheckEvaluation, MemoryCheckRun
from src.models.memory_items import MemoryItem, MemoryItemDomain
from src.corporate_memory.scope import MemoryReader

CHECK_ACTIVE = "active"
CHECK_SUPERSEDED = "superseded"
CHECK_RETIRED = "retired"
EVALUATION_RUNNING = "running"
TRIGGER_RECHECK = "recheck"
EVALUATION_CLOSING_STATUSES = frozenset({"verified", "unverified", "abandoned"})
ATTEMPT_RUNNING = "running"
ATTEMPT_ERROR = "error"
ATTEMPT_FINISHED_STATUSES = frozenset({"passed", "failed", "error"})
LEASE_LOST = {"reason": "lease_lost"}
REMATERIALISED_MISMATCH = "rematerialised_mismatch"
SANDBOX_FULL = "sandbox_full"
CONCURRENCY_CAP = "concurrency_cap"
STOPPED_EARLY = "stopped_early"
BUDGET_WAIT = "budget_wait"


def _new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


def _row(row: Any) -> dict:
    return dict(row._mapping)


def _lease_is_free(evaluations: Any) -> sa.ColumnElement:
    return sa.or_(evaluations.c.lease_expires_at.is_(None), evaluations.c.lease_expires_at <= sa.func.now())


def _advisory_key(name: str) -> int:
    return int.from_bytes(hashlib.sha256(name.encode()).digest()[:8], "big", signed=True)


def _not_recheck(evaluations: Any) -> sa.ColumnElement:
    return evaluations.c.trigger != TRIGGER_RECHECK


def _lease_expiry(seconds: int) -> sa.ColumnElement:
    return sa.func.now() + sa.func.make_interval(0, 0, 0, 0, 0, 0, sa.cast(seconds, sa.Float))


def _visible_source(reader: MemoryReader, table: Any) -> sa.ColumnElement:
    items = MemoryItem.__table__
    proposals = ImprovementProposal.__table__
    hidden_item = sa.exists().where(items.c.id == table.c.item_id, reader.item_clause(items).is_not(sa.true()))
    hidden_proposal = sa.exists().where(
        proposals.c.id == table.c.proposal_id, reader.proposal_clause(proposals).is_not(sa.true())
    )
    has_source = sa.or_(table.c.item_id.is_not(None), table.c.proposal_id.is_not(None))
    return sa.and_(has_source, sa.not_(sa.or_(hidden_item, hidden_proposal)))


def _after_statement_edit(evaluations: Any) -> sa.ColumnElement:
    proposals = ImprovementProposal.__table__
    edited_at = (
        sa.select(sa.cast(proposals.c.payload["statement_edited_at"].astext, evaluations.c.started_at.type))
        .where(proposals.c.id == evaluations.c.proposal_id, visible(proposals))
        .scalar_subquery()
    )
    return sa.or_(edited_at.is_(None), evaluations.c.started_at > edited_at)


class MemoryChecksPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._checks = MemoryCheck.__table__
        self._evaluations = MemoryCheckEvaluation.__table__
        self._runs = MemoryCheckRun.__table__
        self._attempts = MemoryCheckAttempt.__table__

    @contextmanager
    def _conn(self, conn: Connection | None) -> Iterator[Connection]:
        if conn is not None:
            yield conn
            return
        with self._engine.begin() as own:
            yield own

    def create_check(
        self,
        *,
        question: str,
        expectations: dict,
        runs_per_check: int,
        created_by: str,
        proposal_id: str | None = None,
        item_id: str | None = None,
        title: str = "",
        origin: str = "from_proposal",
        source_ref: str | None = None,
        conn: Connection | None = None,
    ) -> dict:
        check_id = _new_id("mchk")
        with self._conn(conn) as c:
            c.execute(
                sa.insert(self._checks).values(
                    id=check_id,
                    title=title,
                    question=question,
                    expectations=expectations,
                    origin=origin,
                    source_ref=source_ref,
                    proposal_id=proposal_id,
                    item_id=item_id,
                    status=CHECK_ACTIVE,
                    runs_per_check=runs_per_check,
                    created_by=created_by,
                )
            )
            return _row(c.execute(sa.select(self._checks).where(self._checks.c.id == check_id)).one())

    def get_check(self, check_id: str, *, reader: MemoryReader) -> dict | None:
        reader.require_organisation()
        with self._engine.connect() as conn:
            row = conn.execute(sa.select(self._checks).where(self._checks.c.id == check_id, _visible_source(reader, self._checks))).first()
        return _row(row) if row is not None else None

    def list_checks(
        self,
        *,
        proposal_id: str | None = None,
        item_id: str | None = None,
        status: str | None = CHECK_ACTIVE,
        limit: int = 50,
        domain_ids: Sequence[str] | None = None,
        reader: MemoryReader,
    ) -> list[dict]:
        reader.require_organisation()
        checks = self._checks
        stmt = sa.select(checks).where(_visible_source(reader, checks)).order_by(checks.c.created_at, checks.c.id).limit(limit)
        if domain_ids is not None:
            stmt = stmt.where(self._in_domains(list(domain_ids)))
        if proposal_id is not None:
            stmt = stmt.where(checks.c.proposal_id == proposal_id)
        if item_id is not None:
            stmt = stmt.where(checks.c.item_id == item_id)
        if status is not None:
            stmt = stmt.where(checks.c.status == status)
        with self._engine.connect() as conn:
            return [_row(r) for r in conn.execute(stmt)]

    def _visible_run(self, reader: MemoryReader, table: Any) -> sa.ColumnElement:
        checks, evaluations = self._checks, self._evaluations
        return sa.and_(
            sa.exists().where(checks.c.id == table.c.check_id, _visible_source(reader, checks)),
            sa.exists().where(evaluations.c.id == table.c.evaluation_id, _visible_source(reader, evaluations)),
        )

    def _in_domains(self, domain_ids: list[str]) -> sa.ColumnElement:
        if not domain_ids:
            return sa.false()
        checks = self._checks
        proposals = ImprovementProposal.__table__
        item_domains = MemoryItemDomain.__table__
        proposal_domains = proposals.c.payload["domain_ids"]
        on_proposal = sa.exists().where(
            proposals.c.id == checks.c.proposal_id,
            sa.func.jsonb_typeof(proposal_domains) == "array",
            proposal_domains.has_any(sa.cast(domain_ids, ARRAY(sa.String))),
            proposals.c.payload["admin_only"].astext.is_distinct_from("true"),
            visible(proposals),
        )
        on_item = sa.exists().where(
            item_domains.c.item_id == checks.c.item_id,
            item_domains.c.domain_id.in_(domain_ids),
            visible(item_domains),
        )
        has_source = sa.or_(checks.c.proposal_id.is_not(None), checks.c.item_id.is_not(None))
        return sa.and_(
            has_source,
            sa.or_(checks.c.proposal_id.is_(None), on_proposal),
            sa.or_(checks.c.item_id.is_(None), on_item),
        )

    def active_checks_for_items(self, item_ids: Sequence[str], *, limit: int, reader: MemoryReader) -> list[dict]:
        reader.require_organisation()
        wanted = list(dict.fromkeys(item_ids))
        if not wanted:
            return []
        checks = self._checks
        ranked = (
            sa.select(
                checks,
                sa.func.row_number()
                .over(partition_by=checks.c.item_id, order_by=(checks.c.created_at.desc(), checks.c.id))
                .label("_rank"),
            )
            .where(
                checks.c.item_id.in_(wanted),
                checks.c.status == CHECK_ACTIVE,
                _visible_source(reader, checks),
                own_clause(checks),
            )
            .subquery()
        )
        stmt = (
            sa.select(*[c for c in ranked.c if c.name != "_rank"])
            .where(ranked.c._rank <= limit)
            .order_by(ranked.c.item_id, ranked.c.created_at.desc(), ranked.c.id)
        )
        with self._engine.connect() as conn:
            return [_row(r) for r in conn.execute(stmt)]

    def adopt_for_item(
        self,
        *,
        proposal_id: str,
        item_id: str,
        supersede_existing: bool,
        keep: Sequence[str] = (),
        conn: Connection,
    ) -> int:
        checks = self._checks
        if supersede_existing:
            conn.execute(
                sa.update(checks)
                .where(checks.c.item_id == item_id, checks.c.status == CHECK_ACTIVE, checks.c.id.not_in(list(keep)))
                .values(status=CHECK_SUPERSEDED, updated_at=sa.func.now())
            )
        rows = conn.execute(
            sa.select(checks.c.id, checks.c.expectations)
            .where(checks.c.proposal_id == proposal_id, checks.c.status == CHECK_ACTIVE)
            .order_by(checks.c.created_at, checks.c.id)
            .with_for_update()
        ).all()
        placeholder = {"memory_item": candidate_item_id(proposal_id)}
        for check_id, expectations in rows:
            adopted = dict(expectations or {})
            if adopted.get("expected_source") == placeholder:
                adopted["expected_source"] = {"memory_item": item_id}
            conn.execute(
                sa.update(checks)
                .where(checks.c.id == check_id)
                .values(item_id=item_id, expectations=adopted, updated_at=sa.func.now())
            )
        return len(rows)

    def retire_checks(
        self,
        *,
        proposal_id: str | None = None,
        item_id: str | None = None,
        created_by: str | None = None,
        conn: Connection | None = None,
    ) -> int:
        if proposal_id is None and item_id is None:
            raise ValueError("retire_checks_needs_a_scope")
        checks = self._checks
        stmt = (
            sa.update(checks)
            .where(checks.c.status == CHECK_ACTIVE)
            .values(status=CHECK_RETIRED, updated_at=sa.func.now())
        )
        if proposal_id is not None:
            stmt = stmt.where(checks.c.proposal_id == proposal_id)
        if item_id is not None:
            stmt = stmt.where(checks.c.item_id == item_id)
        if created_by is not None:
            stmt = stmt.where(checks.c.created_by == created_by)
        with self._conn(conn) as c:
            return c.execute(stmt).rowcount

    def move_authored_checks(self, from_id: str, to_id: str, *, runner: str, conn: Connection) -> int:
        checks = self._checks
        rows = conn.execute(
            sa.select(checks.c.id, checks.c.expectations)
            .where(
                checks.c.proposal_id == from_id,
                checks.c.status == CHECK_ACTIVE,
                checks.c.created_by.is_distinct_from(runner),
            )
            .with_for_update()
        ).all()
        placeholder = {"memory_item": candidate_item_id(from_id)}
        for check_id, expectations in rows:
            moved = dict(expectations or {})
            if moved.get("expected_source") == placeholder:
                moved["expected_source"] = {"memory_item": candidate_item_id(to_id)}
            conn.execute(
                sa.update(checks)
                .where(checks.c.id == check_id)
                .values(proposal_id=to_id, expectations=moved, updated_at=sa.func.now())
            )
        return len(rows)

    def open_evaluation(
        self,
        *,
        proposal_id: str,
        trigger: str,
        runs_per_arm: int,
        margin: float,
        leased_by: str,
        lease_seconds: int,
        attempt_count: int = 1,
    ) -> dict:
        evaluation_id = _new_id("meval")
        evaluations = self._evaluations
        with self._engine.begin() as conn:
            conn.execute(
                sa.insert(evaluations).values(
                    id=evaluation_id,
                    proposal_id=proposal_id,
                    trigger=trigger,
                    status=EVALUATION_RUNNING,
                    runs_per_arm=runs_per_arm,
                    margin=margin,
                    attempt_count=attempt_count,
                    leased_by=leased_by,
                    lease_expires_at=_lease_expiry(lease_seconds),
                )
            )
            return _row(conn.execute(sa.select(evaluations).where(evaluations.c.id == evaluation_id)).one())

    def open_recheck(
        self,
        *,
        item_id: str,
        item_revision: int,
        runs_per_arm: int,
        margin: float,
        leased_by: str,
        lease_seconds: int,
    ) -> dict:
        evaluation_id = _new_id("meval")
        evaluations = self._evaluations
        with self._engine.begin() as conn:
            conn.execute(
                sa.insert(evaluations).values(
                    id=evaluation_id,
                    item_id=item_id,
                    item_revision=item_revision,
                    trigger=TRIGGER_RECHECK,
                    status=EVALUATION_RUNNING,
                    runs_per_arm=runs_per_arm,
                    margin=margin,
                    leased_by=leased_by,
                    lease_expires_at=_lease_expiry(lease_seconds),
                )
            )
            return _row(conn.execute(sa.select(evaluations).where(evaluations.c.id == evaluation_id)).one())

    def record_recheck(self, *, item_id: str, item_revision: int, status: str, reason: str) -> dict:
        if status not in EVALUATION_CLOSING_STATUSES:
            raise ValueError(f"not_an_evaluation_status:{status}")
        evaluation_id = _new_id("meval")
        evaluations = self._evaluations
        with self._engine.begin() as conn:
            conn.execute(
                sa.insert(evaluations).values(
                    id=evaluation_id,
                    item_id=item_id,
                    item_revision=item_revision,
                    trigger=TRIGGER_RECHECK,
                    status=status,
                    reason=reason,
                    runs_per_arm=0,
                    margin=0.0,
                    finished_at=sa.func.now(),
                )
            )
            return _row(conn.execute(sa.select(evaluations).where(evaluations.c.id == evaluation_id)).one())

    def running_recheck(self, item_id: str, *, reader: MemoryReader) -> dict | None:
        reader.require_organisation()
        evaluations = self._evaluations
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.select(evaluations).where(
                    evaluations.c.item_id == item_id,
                    evaluations.c.trigger == TRIGGER_RECHECK,
                    evaluations.c.status == EVALUATION_RUNNING,
                    _visible_source(reader, evaluations),
                )
            ).first()
        return _row(row) if row is not None else None

    def latest_recheck(self, item_id: str, *, reader: MemoryReader) -> dict | None:
        reader.require_organisation()
        evaluations = self._evaluations
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.select(evaluations)
                .where(
                    evaluations.c.item_id == item_id,
                    evaluations.c.trigger == TRIGGER_RECHECK,
                    _visible_source(reader, evaluations),
                )
                .order_by(evaluations.c.started_at.desc(), evaluations.c.id.desc())
                .limit(1)
            ).first()
        return _row(row) if row is not None else None

    def stale_rechecks(self, *, idle_before: datetime, reader: MemoryReader) -> list[dict]:
        reader.require_organisation()
        evaluations = self._evaluations
        stmt = (
            sa.select(evaluations)
            .where(
                evaluations.c.trigger == TRIGGER_RECHECK,
                evaluations.c.status == EVALUATION_RUNNING,
                _lease_is_free(evaluations),
                _visible_source(reader, evaluations),
                sa.func.coalesce(evaluations.c.lease_expires_at, evaluations.c.started_at) < idle_before,
            )
            .order_by(evaluations.c.started_at, evaluations.c.id)
        )
        with self._engine.connect() as conn:
            return [_row(r) for r in conn.execute(stmt)]

    def get_evaluation(self, evaluation_id: str, *, reader: MemoryReader) -> dict | None:
        reader.require_organisation()
        evaluations = self._evaluations
        with self._engine.connect() as conn:
            row = conn.execute(sa.select(evaluations).where(
                    evaluations.c.id == evaluation_id, _visible_source(reader, evaluations)
                )).first()
        return _row(row) if row is not None else None

    def lease_evaluation(self, evaluation_id: str, *, owner: str, seconds: int) -> bool:
        evaluations = self._evaluations
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.update(evaluations)
                .where(
                    evaluations.c.id == evaluation_id,
                    evaluations.c.status == EVALUATION_RUNNING,
                    sa.or_(evaluations.c.leased_by == owner, _lease_is_free(evaluations)),
                )
                .values(leased_by=owner, lease_expires_at=_lease_expiry(seconds))
            )
            return result.rowcount == 1

    def release_evaluation(self, evaluation_id: str, *, owner: str, progressed: bool = True) -> None:
        evaluations = self._evaluations
        with self._engine.begin() as conn:
            conn.execute(
                sa.update(evaluations)
                .where(evaluations.c.id == evaluation_id, evaluations.c.leased_by == owner)
                .values(leased_by=None, lease_expires_at=sa.func.now() if progressed else None)
            )

    def park_evaluation(self, evaluation_id: str, *, owner: str, until: datetime) -> None:
        evaluations = self._evaluations
        with self._engine.begin() as conn:
            conn.execute(
                sa.update(evaluations)
                .where(evaluations.c.id == evaluation_id, evaluations.c.leased_by == owner)
                .values(leased_by=BUDGET_WAIT, lease_expires_at=until)
            )

    def budget_waiting_evaluations(self, *, reader: MemoryReader) -> list[dict]:
        reader.require_organisation()
        evaluations = self._evaluations
        stmt = (
            sa.select(evaluations)
            .where(
                evaluations.c.status == EVALUATION_RUNNING,
                evaluations.c.leased_by == BUDGET_WAIT,
                _not_recheck(evaluations),
                _visible_source(reader, evaluations),
            )
            .order_by(evaluations.c.started_at, evaluations.c.id)
        )
        with self._engine.connect() as conn:
            return [_row(r) for r in conn.execute(stmt)]

    @contextmanager
    def exclusive(self, name: str) -> Iterator[bool]:
        key = _advisory_key(name)
        conn = self._engine.connect()
        acquired = False
        try:
            acquired = bool(conn.execute(sa.select(sa.func.pg_try_advisory_lock(key))).scalar())
            conn.commit()
            yield acquired
        finally:
            try:
                if acquired:
                    conn.execute(sa.select(sa.func.pg_advisory_unlock(key)))
                    conn.commit()
            except Exception:
                conn.invalidate()
                raise
            finally:
                conn.close()

    def abandon_running_attempts(self, evaluation_id: str) -> int:
        attempts = self._attempts
        with self._engine.begin() as conn:
            return conn.execute(
                sa.update(attempts)
                .where(attempts.c.evaluation_id == evaluation_id, attempts.c.status == ATTEMPT_RUNNING)
                .values(
                    status=ATTEMPT_ERROR,
                    detail=attempts.c.detail.op("||")(sa.cast(LEASE_LOST, attempts.c.detail.type)),
                    finished_at=sa.func.now(),
                )
            ).rowcount

    def running_evaluation(self, proposal_id: str, *, reader: MemoryReader) -> dict | None:
        reader.require_organisation()
        evaluations = self._evaluations
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.select(evaluations).where(
                    evaluations.c.proposal_id == proposal_id,
                    evaluations.c.status == EVALUATION_RUNNING,
                    _not_recheck(evaluations),
                    _visible_source(reader, evaluations),
                )
            ).first()
        return _row(row) if row is not None else None

    def leasable_evaluations(self, *, limit: int, proposal_ids: Sequence[str] | None = None, reader: MemoryReader) -> list[dict]:
        reader.require_organisation()
        evaluations = self._evaluations
        stmt = sa.select(evaluations).where(
            evaluations.c.status == EVALUATION_RUNNING, _lease_is_free(evaluations), _not_recheck(evaluations),
            _visible_source(reader, evaluations),
        )
        if proposal_ids is not None:
            stmt = stmt.where(evaluations.c.proposal_id.in_(list(proposal_ids)))
        stmt = stmt.order_by(evaluations.c.started_at, evaluations.c.id).limit(limit)
        with self._engine.connect() as conn:
            return [_row(r) for r in conn.execute(stmt)]

    def set_regression_checks(self, evaluation_id: str, check_ids: Sequence[str]) -> None:
        evaluations = self._evaluations
        with self._engine.begin() as conn:
            conn.execute(
                sa.update(evaluations)
                .where(evaluations.c.id == evaluation_id)
                .values(regression_check_ids=list(check_ids))
            )

    def close_evaluation(
        self,
        evaluation_id: str,
        *,
        status: str,
        reason: str,
        baseline_rate: float | None,
        candidate_rate: float | None,
        cost_usd: float,
        conn: Connection | None = None,
    ) -> bool:
        if status not in EVALUATION_CLOSING_STATUSES:
            raise ValueError(f"not_an_evaluation_status:{status}")
        evaluations = self._evaluations
        with self._conn(conn) as c:
            result = c.execute(
                sa.update(evaluations)
                .where(evaluations.c.id == evaluation_id, evaluations.c.status == EVALUATION_RUNNING)
                .values(
                    status=status,
                    reason=reason,
                    baseline_rate=baseline_rate,
                    candidate_rate=candidate_rate,
                    cost_usd=cost_usd,
                    leased_by=None,
                    lease_expires_at=None,
                    finished_at=sa.func.now(),
                )
            )
            return result.rowcount == 1

    def stale_evaluations(self, *, idle_before: datetime, reader: MemoryReader) -> list[dict]:
        reader.require_organisation()
        evaluations = self._evaluations
        stmt = (
            sa.select(evaluations)
            .where(
                evaluations.c.status == EVALUATION_RUNNING,
                _lease_is_free(evaluations),
                evaluations.c.leased_by.is_distinct_from(BUDGET_WAIT),
                sa.func.coalesce(evaluations.c.lease_expires_at, evaluations.c.started_at) < idle_before,
                _not_recheck(evaluations),
                _visible_source(reader, evaluations),
            )
            .order_by(evaluations.c.started_at, evaluations.c.id)
        )
        with self._engine.connect() as conn:
            return [_row(r) for r in conn.execute(stmt)]

    def latest_evaluation(self, proposal_id: str, *, reader: MemoryReader) -> dict | None:
        reader.require_organisation()
        evaluations = self._evaluations
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.select(evaluations)
                .where(
                    evaluations.c.proposal_id == proposal_id,
                    _not_recheck(evaluations),
                    _after_statement_edit(evaluations),
                    _visible_source(reader, evaluations),
                )
                .order_by(evaluations.c.started_at.desc(), evaluations.c.id.desc())
                .limit(1)
            ).first()
        return _row(row) if row is not None else None

    def latest_evaluations(self, proposal_ids: Sequence[str], *, reader: MemoryReader) -> dict[str, dict]:
        reader.require_organisation()
        wanted = list(dict.fromkeys(proposal_ids))
        if not wanted:
            return {}
        evaluations = self._evaluations
        stmt = (
            sa.select(evaluations)
            .distinct(evaluations.c.proposal_id)
            .where(
                evaluations.c.proposal_id.in_(wanted),
                _after_statement_edit(evaluations),
                _visible_source(reader, evaluations),
            )
            .order_by(evaluations.c.proposal_id, evaluations.c.started_at.desc(), evaluations.c.id.desc())
        )
        with self._engine.connect() as conn:
            return {row.proposal_id: _row(row) for row in conn.execute(stmt)}

    def evaluation_count(self, proposal_id: str, *, reader: MemoryReader) -> int:
        reader.require_organisation()
        evaluations = self._evaluations
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.select(sa.func.count())
                    .select_from(evaluations)
                    .where(
                        evaluations.c.proposal_id == proposal_id,
                        _not_recheck(evaluations),
                        _after_statement_edit(evaluations),
                        _visible_source(reader, evaluations),
                    )
                ).scalar()
                or 0
            )

    def evaluation_reasons(self, proposal_id: str, *, reader: MemoryReader) -> list[str]:
        reader.require_organisation()
        evaluations = self._evaluations
        stmt = sa.select(evaluations.c.reason).where(
            evaluations.c.proposal_id == proposal_id,
            evaluations.c.reason.is_not(None),
            _not_recheck(evaluations),
            _after_statement_edit(evaluations),
            _visible_source(reader, evaluations),
        )
        with self._engine.connect() as conn:
            return [str(reason) for reason in conn.execute(stmt).scalars()]

    def ensure_run(self, *, evaluation_id: str, check_id: str, arm: str, role: str, overlay: list[str] | None) -> dict:
        runs = self._runs
        with self._engine.begin() as conn:
            conn.execute(
                pg_insert(runs)
                .values(
                    id=_new_id("mrun"),
                    evaluation_id=evaluation_id,
                    check_id=check_id,
                    arm=arm,
                    role=role,
                    overlay=overlay,
                )
                .on_conflict_do_nothing(constraint="uq_memory_check_runs_eval_check_arm")
            )
            return _row(
                conn.execute(
                    sa.select(runs).where(
                        runs.c.evaluation_id == evaluation_id, runs.c.check_id == check_id, runs.c.arm == arm
                    )
                ).one()
            )

    def runs_for_evaluation(self, evaluation_id: str, *, reader: MemoryReader) -> list[dict]:
        reader.require_organisation()
        runs = self._runs
        with self._engine.connect() as conn:
            return [
                _row(r)
                for r in conn.execute(
                    sa.select(runs)
                    .where(runs.c.evaluation_id == evaluation_id, self._visible_run(reader, runs))
                    .order_by(runs.c.created_at, runs.c.arm, runs.c.id)
                )
            ]

    def runs_for_check(
        self, check_id: str, *, limit: int = 20, roles: Sequence[str] | None = None, reader: MemoryReader
    ) -> list[dict]:
        reader.require_organisation()
        runs = self._runs
        role_filter = runs.c.role.in_(list(roles)) if roles is not None else sa.true()
        with self._engine.connect() as conn:
            return [
                _row(r)
                for r in conn.execute(
                    sa.select(runs)
                    .where(runs.c.check_id == check_id, role_filter, self._visible_run(reader, runs))
                    .order_by(runs.c.created_at.desc(), runs.c.id.desc())
                    .limit(limit)
                )
            ]

    def close_run(
        self,
        run_id: str,
        *,
        verdict: str,
        passes: int,
        attempts: int,
        detail: dict,
        retrieval_set: list,
        attempts_detail: list,
        knowledge_fingerprint: str | None,
        cost_usd: float,
    ) -> None:
        runs = self._runs
        with self._engine.begin() as conn:
            conn.execute(
                sa.update(runs)
                .where(runs.c.id == run_id)
                .values(
                    verdict=verdict,
                    passes=passes,
                    attempts=attempts,
                    detail=detail,
                    retrieval_set=retrieval_set,
                    attempts_detail=attempts_detail,
                    knowledge_fingerprint=knowledge_fingerprint,
                    cost_usd=cost_usd,
                    closed_at=sa.func.now(),
                )
            )

    def add_attempt(
        self,
        *,
        session_id: str,
        run_id: str,
        evaluation_id: str,
        check_id: str,
        arm: str,
        ordinal: int,
        proposal_ids: Sequence[str],
    ) -> dict:
        attempts = self._attempts
        with self._engine.begin() as conn:
            conn.execute(
                sa.insert(attempts).values(
                    session_id=session_id,
                    run_id=run_id,
                    evaluation_id=evaluation_id,
                    check_id=check_id,
                    arm=arm,
                    ordinal=ordinal,
                    proposal_ids=list(proposal_ids),
                    status=ATTEMPT_RUNNING,
                )
            )
            return _row(conn.execute(sa.select(attempts).where(attempts.c.session_id == session_id)).one())

    def attempt_for_session(self, session_id: str, *, reader: MemoryReader) -> dict | None:
        reader.require_organisation()
        attempts = self._attempts
        with self._engine.connect() as conn:
            row = conn.execute(sa.select(attempts).where(
                    attempts.c.session_id == session_id, self._visible_run(reader, attempts)
                )).first()
        return _row(row) if row is not None else None

    def mark_materialised(
        self,
        session_id: str,
        *,
        rules_fingerprint: str,
        overlay_fingerprint: str | None,
        delivered_ids: Sequence[str],
    ) -> None:
        attempts = self._attempts
        with self._engine.begin() as conn:
            current = conn.execute(
                sa.select(attempts.c.detail, attempts.c.rules_fingerprint, attempts.c.overlay_fingerprint)
                .where(attempts.c.session_id == session_id)
                .with_for_update()
            ).first()
            if current is None:
                return
            stored = dict(current.detail or {})
            if current.rules_fingerprint is None:
                values = {
                    "rules_fingerprint": rules_fingerprint,
                    "overlay_fingerprint": overlay_fingerprint,
                    "detail": {**stored, "delivered_ids": list(delivered_ids)},
                }
            elif (current.rules_fingerprint, current.overlay_fingerprint) == (rules_fingerprint, overlay_fingerprint):
                return
            elif stored.get(REMATERIALISED_MISMATCH):
                return
            else:
                values = {"detail": {**stored, REMATERIALISED_MISMATCH: True}}
            conn.execute(sa.update(attempts).where(attempts.c.session_id == session_id).values(**values))

    def finish_attempt(self, session_id: str, *, status: str, detail: dict, cost_usd: float) -> None:
        if status not in ATTEMPT_FINISHED_STATUSES:
            raise ValueError(f"not_an_attempt_status:{status}")
        attempts = self._attempts
        with self._engine.begin() as conn:
            conn.execute(
                sa.update(attempts)
                .where(attempts.c.session_id == session_id, attempts.c.status == ATTEMPT_RUNNING)
                .values(
                    status=status,
                    detail=attempts.c.detail.op("||")(sa.cast(detail, attempts.c.detail.type)),
                    cost_usd=cost_usd,
                    finished_at=sa.func.now(),
                )
            )

    def proposal_evaluation_mean_cost(
        self, *, since: datetime, exclude_reason: str, reader: MemoryReader
    ) -> float | None:
        reader.require_organisation()
        evaluations, attempts = self._evaluations, self._attempts
        stmt = sa.select(sa.func.avg(evaluations.c.cost_usd)).where(
            evaluations.c.proposal_id.is_not(None),
            evaluations.c.trigger != "recheck",
            evaluations.c.status != EVALUATION_RUNNING,
            evaluations.c.finished_at >= since,
            evaluations.c.reason.is_distinct_from(exclude_reason),
            evaluations.c.cost_usd > 0,
            sa.exists().where(attempts.c.evaluation_id == evaluations.c.id),
        )
        with self._engine.connect() as conn:
            value = conn.execute(stmt).scalar()
        return float(value) if value is not None else None

    def settle_costs_from_ledger(self, *, finished_since: datetime, finished_before: datetime) -> int:
        attempts = sa.text(
            "UPDATE memory_check_attempts a SET cost_usd = l.cost FROM ("
            " SELECT a2.session_id, CAST(COALESCE(SUM(c.cost_usd), 0) AS DOUBLE PRECISION) AS cost"
            " FROM memory_check_attempts a2 LEFT JOIN llm_calls c ON c.session_id = a2.session_id"
            " WHERE a2.status <> :running AND a2.finished_at >= :since AND a2.finished_at < :before"
            " GROUP BY a2.session_id) l"
            " WHERE a.session_id = l.session_id AND ABS(a.cost_usd - l.cost) > 1e-9"
        )
        runs = sa.text(
            "UPDATE memory_check_runs r SET cost_usd = s.cost FROM ("
            " SELECT r2.id, COALESCE(SUM(a.cost_usd), 0) AS cost FROM memory_check_runs r2"
            " JOIN memory_check_evaluations e ON e.id = r2.evaluation_id"
            " LEFT JOIN memory_check_attempts a ON a.run_id = r2.id"
            " WHERE e.status <> :evaluating AND e.finished_at >= :since AND e.finished_at < :before"
            " GROUP BY r2.id) s"
            " WHERE r.id = s.id AND ABS(r.cost_usd - s.cost) > 1e-9"
        )
        evaluations = sa.text(
            "UPDATE memory_check_evaluations e SET cost_usd = s.cost FROM ("
            " SELECT e2.id,"
            " COALESCE((SELECT SUM(a.cost_usd) FROM memory_check_attempts a WHERE a.evaluation_id = e2.id), 0)"
            " + CAST(COALESCE((SELECT SUM(c.cost_usd) FROM llm_calls c"
            " WHERE e2.proposal_id IS NOT NULL AND c.workload = :workload AND c.purpose = :drafting"
            " AND c.subject_id = e2.proposal_id AND c.created_at >= e2.started_at"
            " AND c.created_at <= e2.finished_at), 0) AS DOUBLE PRECISION) AS cost"
            " FROM memory_check_evaluations e2"
            " WHERE e2.status <> :evaluating AND e2.finished_at >= :since AND e2.finished_at < :before) s"
            " WHERE e.id = s.id AND ABS(e.cost_usd - s.cost) > 1e-9"
        )
        params = {
            "running": ATTEMPT_RUNNING,
            "evaluating": EVALUATION_RUNNING,
            "workload": CHECK_WORKLOAD,
            "drafting": CHECK_DRAFT_PURPOSE,
            "since": finished_since,
            "before": finished_before,
        }
        with self._engine.begin() as conn:
            return sum(conn.execute(statement, params).rowcount for statement in (attempts, runs, evaluations))

    def attempts_for_run(self, run_id: str, *, reader: MemoryReader) -> list[dict]:
        reader.require_organisation()
        attempts = self._attempts
        with self._engine.connect() as conn:
            return [
                _row(r)
                for r in conn.execute(
                    sa.select(attempts)
                    .where(attempts.c.run_id == run_id, self._visible_run(reader, attempts))
                    .order_by(attempts.c.ordinal, attempts.c.created_at, attempts.c.session_id)
                )
            ]
