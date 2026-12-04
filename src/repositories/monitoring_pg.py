from __future__ import annotations

import uuid
import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any, cast

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY, insert
from sqlalchemy.engine import Connection, Engine

from src.models.monitoring import (
    MonitoringDeliveryReceipt,
    MonitoringEvaluation,
    MonitoringEvaluationRequest,
    MonitoringFinding,
    MonitoringFindingState,
    MonitoringIndicator,
    MonitoringSelection,
    MonitoringSet,
)
from src.models.home_pins import HomePin
from src.monitoring.schemas import MAX_INDICATORS, MonitoringRefused

SETS = cast(sa.Table, MonitoringSet.__table__)
INDICATORS = cast(sa.Table, MonitoringIndicator.__table__)
SELECTIONS = cast(sa.Table, MonitoringSelection.__table__)
EVALUATIONS = cast(sa.Table, MonitoringEvaluation.__table__)
REQUESTS = cast(sa.Table, MonitoringEvaluationRequest.__table__)
FINDINGS = cast(sa.Table, MonitoringFinding.__table__)
STATES = cast(sa.Table, MonitoringFindingState.__table__)
RECEIPTS = cast(sa.Table, MonitoringDeliveryReceipt.__table__)
HOME_PINS = cast(sa.Table, HomePin.__table__)
ACTIVE = ("queued", "running")


class MonitoringConflict(ValueError):
    def __init__(self, code: str, current_revision: int | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.current_revision = current_revision


def _now() -> datetime:
    return datetime.now(UTC)


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


def _one(conn: Connection, statement: Any) -> dict[str, Any] | None:
    row = conn.execute(statement).mappings().first()
    return dict(row) if row is not None else None


def _all(conn: Connection, statement: Any) -> list[dict[str, Any]]:
    return [dict(row) for row in conn.execute(statement).mappings()]


def _set_lock(conn: Connection, set_id: str, expected_revision: int | None = None) -> dict[str, Any]:
    row = _one(conn, sa.select(SETS).where(SETS.c.id == set_id).with_for_update())
    if row is None:
        raise ValueError("set_not_found")
    if expected_revision is not None and row["config_revision"] != expected_revision:
        raise MonitoringConflict("config_changed", row["config_revision"])
    return row


def _advance_config(conn: Connection, set_id: str) -> None:
    conn.execute(
        SETS.update().where(SETS.c.id == set_id).values(config_revision=SETS.c.config_revision + 1, updated_at=_now())
    )


def _require_indicator_capacity(conn: Connection, set_id: str) -> None:
    count = conn.execute(
        sa.select(sa.func.count()).select_from(INDICATORS).where(INDICATORS.c.set_id == set_id)
    ).scalar_one()
    if count >= MAX_INDICATORS:
        raise MonitoringRefused(
            "monitoring_indicator_limit",
            f"An indicator set supports at most {MAX_INDICATORS} indicators. Remove an indicator or create another set.",
            status=409,
        )


def _bind_request(conn: Connection, set_id: str, request_key: str | None, evaluation_id: str) -> None:
    if request_key:
        conn.execute(REQUESTS.insert().values(set_id=set_id, request_key=request_key, evaluation_id=evaluation_id))


def _lease_current(conn: Connection, job_id: str | None, attempt_token: str) -> bool:
    if job_id is None:
        return True
    row = (
        conn.execute(sa.text("SELECT status, lease_token FROM jobs WHERE id = :id FOR UPDATE"), {"id": job_id})
        .mappings()
        .first()
    )
    return row is not None and row["status"] == "running" and row["lease_token"] == attempt_token


def _reconcile_evaluation_jobs(conn: Connection, set_id: str | None, limit: int) -> int:
    rows = conn.execute(
        sa.text(
            """UPDATE monitoring_evaluations AS evaluation
               SET status = CASE WHEN EXISTS (
                       SELECT 1 FROM jobs AS job WHERE job.id = evaluation.job_id
                         AND (job.status = 'cancelled' OR job.error = 'cancelled_by_admin')
                   ) THEN 'cancelled' ELSE 'failed' END,
                   error_code = CASE
                       WHEN NOT EXISTS (SELECT 1 FROM jobs AS job WHERE job.id = evaluation.job_id)
                           THEN 'monitoring_job_missing'
                       WHEN EXISTS (SELECT 1 FROM jobs AS job WHERE job.id = evaluation.job_id
                           AND (job.status = 'cancelled' OR job.error = 'cancelled_by_admin'))
                           THEN 'monitoring_job_cancelled'
                       WHEN EXISTS (SELECT 1 FROM jobs AS job WHERE job.id = evaluation.job_id
                           AND job.error = 'lease expired after max attempts')
                           THEN 'monitoring_job_exhausted'
                       WHEN EXISTS (SELECT 1 FROM jobs AS job WHERE job.id = evaluation.job_id AND job.status = 'done')
                           THEN 'monitoring_job_finished_without_result'
                       ELSE 'monitoring_job_failed'
                   END,
                   error_message = NULL,
                   finished_at = :now
               WHERE evaluation.id IN (
                   SELECT candidate.id FROM monitoring_evaluations AS candidate
                   LEFT JOIN jobs AS job ON job.id = candidate.job_id
                   WHERE candidate.status IN ('queued', 'running') AND candidate.job_id IS NOT NULL
                     AND candidate.set_id = COALESCE(:set_id, candidate.set_id)
                     AND (job.id IS NULL OR job.status NOT IN ('queued', 'running'))
                   ORDER BY candidate.created_at, candidate.id LIMIT :limit
                   FOR UPDATE OF candidate
               )
                 AND evaluation.status IN ('queued', 'running')
                 AND evaluation.job_id IS NOT NULL
                 AND NOT EXISTS (SELECT 1 FROM jobs AS live
                     WHERE live.id = evaluation.job_id AND live.status IN ('queued', 'running'))
               RETURNING evaluation.id"""
        ),
        {"now": _now(), "set_id": set_id, "limit": min(max(limit, 1), 1000)},
    ).all()
    return len(rows)


def _notification_lock(conn: Connection, user_id: str, finding_id: str) -> None:
    conn.execute(
        sa.text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
        {"key": f"monitoring-notification:{user_id}:{finding_id}"},
    )


class MonitoringPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def get_set(self, set_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _one(conn, sa.select(SETS).where(SETS.c.id == set_id))

    def list_sets(
        self, owner_user_id: str | None = None, *, selection: dict[str, list[str]] | None = None
    ) -> list[dict[str, Any]]:
        query = sa.select(SETS).order_by(SETS.c.created_at, SETS.c.id)
        if owner_user_id is not None:
            query = query.where(SETS.c.owner_user_id == owner_user_id)
        if selection is not None:
            set_ids = sa.bindparam("selected_sets", selection["set_ids"], type_=ARRAY(sa.Text))
            indicator_ids = sa.bindparam("selected_indicators", selection["indicator_ids"], type_=ARRAY(sa.Text))
            indicator_sets = sa.select(INDICATORS.c.set_id).where(INDICATORS.c.id == sa.any_(indicator_ids))
            query = query.where(sa.or_(SETS.c.id == sa.any_(set_ids), SETS.c.id.in_(indicator_sets)))
        with self._engine.connect() as conn:
            return _all(conn, query)

    def home_pin_users(self, *, after_user_id: str | None = None, limit: int = 100) -> list[str]:
        owners = (
            sa.select(HOME_PINS.c.user_id.label("user_id"))
            .union(sa.select(SETS.c.owner_user_id.label("user_id")).where(SETS.c.id.startswith("iset_home_")))
            .subquery()
        )
        query = sa.select(owners.c.user_id).order_by(owners.c.user_id).limit(min(max(limit, 1), 1000))
        if after_user_id is not None:
            query = query.where(owners.c.user_id > after_user_id)
        with self._engine.connect() as conn:
            return list(conn.execute(query).scalars())

    def sync_home_pins(self, user_id: str, *, now: datetime) -> dict[str, Any]:
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"home_pins:{user_id}"})
            return self._sync_home_pins_on(conn, user_id, now)

    def remove_owned_home_pins(
        self, user_id: str, *, pin_id: str | None = None, expected_revision: int | None = None
    ) -> list[dict[str, Any]]:
        from src.monitoring.home_pins import home_pin_set_id

        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"home_pins:{user_id}"})
            if expected_revision is not None:
                _set_lock(conn, home_pin_set_id(user_id), expected_revision)
            statement = HOME_PINS.delete().where(HOME_PINS.c.user_id == user_id)
            if pin_id is not None:
                statement = statement.where(HOME_PINS.c.id == pin_id)
            removed = _all(conn, statement.returning(HOME_PINS))
            if removed:
                self._sync_home_pins_on(conn, user_id, _now())
            return removed

    def _sync_home_pins_on(self, conn: Connection, user_id: str, now: datetime) -> dict[str, Any]:
        from src.monitoring.home_pins import home_pin_set_id

        set_id = home_pin_set_id(user_id)
        pins = _all(
            conn,
            sa.select(HOME_PINS).where(HOME_PINS.c.user_id == user_id).order_by(HOME_PINS.c.position, HOME_PINS.c.id),
        )
        existing = _one(conn, sa.select(SETS).where(SETS.c.id == set_id))
        if not pins and existing is None:
            return {"set_id": set_id, "pins": 0, "added": 0, "updated": 0, "removed": 0, "created": False}
        inserted = conn.execute(
            insert(SETS)
            .values(
                id=set_id,
                owner_user_id=user_id,
                name="Your numbers",
                scope="personal",
                group_ids=[],
                context={},
                cadence={"schedule": "daily 07:00", "timezone": "UTC"},
                next_due_at=now,
            )
            .on_conflict_do_nothing(index_elements=[SETS.c.id])
            .returning(SETS.c.id)
        ).first()
        parent = _set_lock(conn, set_id)
        if parent["owner_user_id"] != user_id or parent["scope"] != "personal":
            raise MonitoringConflict("home_pin_set_changed", parent["config_revision"])
        pinned_ids = {pin["id"] for pin in pins}
        removed_ids = [
            row["id"]
            for row in _all(conn, sa.select(INDICATORS).where(INDICATORS.c.set_id == set_id))
            if row["source"].get("_home_pin_id") and row["source"]["_home_pin_id"] not in pinned_ids
        ]
        if removed_ids:
            conn.execute(INDICATORS.delete().where(INDICATORS.c.id.in_(removed_ids)))
        added = 0
        updated = 0
        for pin in pins:
            if pin["kind"] == "metric":
                source = {"kind": "metric", "metric_id": pin["query_name"], "_home_pin_id": pin["id"]}
            elif pin["kind"] == "artifact":
                source = {
                    "kind": "artifact",
                    "artifact_id": pin["artifact_id"],
                    "query_name": pin["query_name"],
                    "_home_pin_id": pin["id"],
                }
            elif pin["kind"] == "usage":
                source = {"kind": "usage", "key": pin["query_name"], "_home_pin_id": pin["id"]}
            elif pin["kind"] == "app":
                source = {
                    "kind": "app",
                    "app": pin["artifact_id"],
                    "metric": pin["query_name"],
                    "_home_pin_id": pin["id"],
                }
            else:
                raise ValueError("unsupported_home_pin_kind")
            identifier = "ind_home_" + hashlib.sha256(f"{user_id}:{pin['id']}".encode()).hexdigest()[:32]
            current = _one(conn, sa.select(INDICATORS).where(INDICATORS.c.id == identifier))
            if current is None:
                _require_indicator_capacity(conn, set_id)
                conn.execute(
                    INDICATORS.insert().values(
                        id=identifier, set_id=set_id, name=pin["query_name"], source=source, position=pin["position"]
                    )
                )
                added += 1
            elif current["set_id"] != set_id:
                raise MonitoringConflict("home_pin_indicator_changed", parent["config_revision"])
            elif current["source"] != source:
                conn.execute(
                    INDICATORS.update()
                    .where(INDICATORS.c.id == identifier)
                    .values(source=source, config_revision=INDICATORS.c.config_revision + 1, updated_at=now)
                )
                updated += 1
        if added or updated or removed_ids:
            _advance_config(conn, set_id)
            remains = conn.execute(sa.select(INDICATORS.c.id).where(INDICATORS.c.set_id == set_id).limit(1)).first()
            conn.execute(SETS.update().where(SETS.c.id == set_id).values(next_due_at=now if remains else None))
            conn.execute(
                EVALUATIONS.update()
                .where(EVALUATIONS.c.set_id == set_id, EVALUATIONS.c.status.in_(ACTIVE))
                .values(status="superseded", finished_at=now)
            )
        if pins:
            conn.execute(
                insert(SELECTIONS).values(id=_id("isel"), user_id=user_id, set_id=set_id).on_conflict_do_nothing()
            )
        else:
            conn.execute(SELECTIONS.delete().where(SELECTIONS.c.user_id == user_id, SELECTIONS.c.set_id == set_id))
        return {
            "set_id": set_id,
            "pins": len(pins),
            "added": added,
            "updated": updated,
            "removed": len(removed_ids),
            "created": inserted is not None,
        }

    def save_set(
        self,
        owner_user_id: str,
        payload: dict[str, Any],
        set_id: str | None = None,
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        allowed = {"name", "scope", "group_ids", "agent_id", "context", "cadence", "enabled", "next_due_at"}
        values = {key: value for key, value in payload.items() if key in allowed}
        with self._engine.begin() as conn:
            if set_id is None:
                values = {"scope": "personal", "group_ids": [], "context": {}, "cadence": {}, **values}
                return (
                    _one(
                        conn,
                        SETS.insert().values(id=_id("iset"), owner_user_id=owner_user_id, **values).returning(SETS),
                    )
                    or {}
                )
            row = _set_lock(conn, set_id, expected_revision)
            if row["owner_user_id"] != owner_user_id:
                raise ValueError("owner_mismatch")
            return (
                _one(
                    conn,
                    SETS.update()
                    .where(SETS.c.id == set_id)
                    .values(**values, config_revision=row["config_revision"] + 1, updated_at=_now())
                    .returning(SETS),
                )
                or {}
            )

    def delete_set(self, set_id: str) -> bool:
        with self._engine.begin() as conn:
            return conn.execute(SETS.delete().where(SETS.c.id == set_id)).rowcount > 0

    def get_indicator(self, indicator_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _one(conn, sa.select(INDICATORS).where(INDICATORS.c.id == indicator_id))

    def list_indicators(self, set_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return _all(
                conn,
                sa.select(INDICATORS)
                .where(INDICATORS.c.set_id == set_id)
                .order_by(INDICATORS.c.position, INDICATORS.c.id),
            )

    def save_indicator(
        self,
        set_id: str,
        payload: dict[str, Any],
        indicator_id: str | None = None,
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        values = {key: value for key, value in payload.items() if key in {"name", "source", "position"}}
        with self._engine.begin() as conn:
            _set_lock(conn, set_id, expected_revision)
            if indicator_id is None:
                _require_indicator_capacity(conn, set_id)
                if "position" not in values:
                    top = conn.execute(
                        sa.select(sa.func.max(INDICATORS.c.position)).where(INDICATORS.c.set_id == set_id)
                    ).scalar_one()
                    values["position"] = int(top) + 1 if top is not None else 0
                row = _one(
                    conn, INDICATORS.insert().values(id=_id("ind"), set_id=set_id, **values).returning(INDICATORS)
                )
            else:
                row = _one(
                    conn,
                    INDICATORS.update()
                    .where(INDICATORS.c.id == indicator_id, INDICATORS.c.set_id == set_id)
                    .values(**values, config_revision=INDICATORS.c.config_revision + 1, updated_at=_now())
                    .returning(INDICATORS),
                )
                if row is None:
                    raise ValueError("indicator_not_found")
            _advance_config(conn, set_id)
            return row or {}

    def delete_indicator(self, set_id: str, indicator_id: str, expected_revision: int | None = None) -> bool:
        with self._engine.begin() as conn:
            _set_lock(conn, set_id, expected_revision)
            count = conn.execute(
                INDICATORS.delete().where(INDICATORS.c.id == indicator_id, INDICATORS.c.set_id == set_id)
            ).rowcount
            if count:
                _advance_config(conn, set_id)
            return count > 0

    def selection(self, user_id: str) -> dict[str, list[str]]:
        with self._engine.connect() as conn:
            rows = _all(
                conn,
                sa.select(SELECTIONS)
                .where(SELECTIONS.c.user_id == user_id)
                .order_by(SELECTIONS.c.created_at, SELECTIONS.c.id),
            )
        return {
            "set_ids": [r["set_id"] for r in rows if r["set_id"]],
            "indicator_ids": [r["indicator_id"] for r in rows if r["indicator_id"]],
        }

    def followers(self, set_id: str) -> list[str]:
        query = (
            sa.select(SELECTIONS.c.user_id)
            .outerjoin(INDICATORS, INDICATORS.c.id == SELECTIONS.c.indicator_id)
            .where(sa.or_(SELECTIONS.c.set_id == set_id, INDICATORS.c.set_id == set_id))
            .distinct()
        )
        with self._engine.connect() as conn:
            return list(conn.execute(query).scalars())

    def selected_set_ids(self, user_id: str) -> list[str]:
        query = (
            sa.select(SELECTIONS.c.set_id)
            .where(SELECTIONS.c.user_id == user_id, SELECTIONS.c.set_id.is_not(None))
            .union(
                sa.select(INDICATORS.c.set_id)
                .join(SELECTIONS, SELECTIONS.c.indicator_id == INDICATORS.c.id)
                .where(SELECTIONS.c.user_id == user_id)
            )
        )
        with self._engine.connect() as conn:
            return list(conn.execute(query).scalars())

    @contextmanager
    def notification_guard(self, user_id: str, finding_id: str) -> Iterator[None]:
        with self._engine.begin() as conn:
            _notification_lock(conn, user_id, finding_id)
            yield

    def select(
        self, user_id: str, set_id: str | None = None, indicator_id: str | None = None, selected: bool = True
    ) -> dict[str, list[str]]:
        if bool(set_id) == bool(indicator_id):
            raise ValueError("one_selection_target_required")
        with self._engine.begin() as conn:
            target = SELECTIONS.c.set_id == set_id if set_id else SELECTIONS.c.indicator_id == indicator_id
            if selected:
                conn.execute(
                    insert(SELECTIONS)
                    .values(id=_id("isel"), user_id=user_id, set_id=set_id, indicator_id=indicator_id)
                    .on_conflict_do_nothing()
                )
            else:
                conn.execute(SELECTIONS.delete().where(SELECTIONS.c.user_id == user_id, target))
        return self.selection(user_id)

    def begin_evaluation(
        self,
        set_id: str,
        expected_revision: int,
        trigger: str = "manual",
        requested_by: str | None = None,
        idempotency_key: str | None = None,
        *,
        expected_due: datetime | None = None,
        next_due: datetime | None = None,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            row = _set_lock(conn, set_id, expected_revision)
            if not row["enabled"]:
                raise ValueError("monitoring_disabled")
            _reconcile_evaluation_jobs(conn, set_id, 1)
            if idempotency_key:
                existing = _one(
                    conn,
                    sa.select(EVALUATIONS)
                    .join(REQUESTS, REQUESTS.c.evaluation_id == EVALUATIONS.c.id)
                    .where(REQUESTS.c.set_id == set_id, REQUESTS.c.request_key == idempotency_key),
                )
                if existing:
                    return {**existing, "deduped": True}
            if expected_due is not None:
                if row["next_due_at"] != expected_due or next_due is None or next_due <= expected_due:
                    raise MonitoringConflict("schedule_changed", row["config_revision"])
                conn.execute(SETS.update().where(SETS.c.id == set_id).values(next_due_at=next_due))
            elif next_due is not None:
                raise ValueError("expected_due_required")
            active = _one(
                conn, sa.select(EVALUATIONS).where(EVALUATIONS.c.set_id == set_id, EVALUATIONS.c.status.in_(ACTIVE))
            )
            if active:
                if active["config_revision"] == expected_revision:
                    _bind_request(conn, set_id, idempotency_key, active["id"])
                    return {**active, "deduped": True}
                conn.execute(
                    EVALUATIONS.update()
                    .where(EVALUATIONS.c.id == active["id"])
                    .values(status="superseded", finished_at=_now())
                )
            top = conn.execute(
                sa.select(sa.func.max(EVALUATIONS.c.sequence)).where(EVALUATIONS.c.set_id == set_id)
            ).scalar_one()
            created = _one(
                conn,
                EVALUATIONS.insert()
                .values(
                    id=_id("ieval"),
                    set_id=set_id,
                    sequence=int(top or 0) + 1,
                    config_revision=expected_revision,
                    trigger=trigger,
                    requested_by=requested_by,
                    idempotency_key=idempotency_key,
                    status="queued",
                )
                .returning(EVALUATIONS),
            )
            if created:
                _bind_request(conn, set_id, idempotency_key, created["id"])
            return {**(created or {}), "deduped": False}

    def get_evaluation(self, evaluation_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _one(conn, sa.select(EVALUATIONS).where(EVALUATIONS.c.id == evaluation_id))

    def latest_evaluation(self, set_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _one(
                conn,
                sa.select(EVALUATIONS)
                .where(EVALUATIONS.c.set_id == set_id)
                .order_by(EVALUATIONS.c.sequence.desc())
                .limit(1),
            )

    def claim_evaluation(
        self, evaluation_id: str, attempt_token: str, job_id: str | None = None
    ) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            if not _lease_current(conn, job_id, attempt_token):
                return None
            current = _one(conn, sa.select(EVALUATIONS).where(EVALUATIONS.c.id == evaluation_id).with_for_update())
            if current is None or current["status"] not in ACTIVE:
                return None
            if current["job_id"] is not None and current["job_id"] != job_id:
                return None
            if current["status"] == "running" and current["attempt_token"] == attempt_token:
                return current
            if job_id is None and current["status"] != "queued":
                return None
            return _one(
                conn,
                EVALUATIONS.update()
                .where(EVALUATIONS.c.id == evaluation_id, EVALUATIONS.c.status.in_(ACTIVE))
                .values(
                    status="running",
                    attempt_token=attempt_token,
                    started_at=_now(),
                    authority_proof=None,
                    session_id=None,
                    job_id=job_id,
                )
                .returning(EVALUATIONS),
            )

    def update_evaluation_context(
        self, evaluation_id: str, attempt_token: str, authority_proof: dict[str, Any], session_id: str | None = None
    ) -> dict[str, Any] | None:
        values: dict[str, Any] = {"authority_proof": authority_proof}
        if session_id is not None:
            values["session_id"] = session_id
        with self._engine.begin() as conn:
            return _one(
                conn,
                EVALUATIONS.update()
                .where(
                    EVALUATIONS.c.id == evaluation_id,
                    EVALUATIONS.c.status == "running",
                    EVALUATIONS.c.attempt_token == attempt_token,
                )
                .values(**values)
                .returning(EVALUATIONS),
            )

    def set_evaluation_job(self, evaluation_id: str, job_id: str) -> bool:
        with self._engine.begin() as conn:
            return (
                conn.execute(
                    EVALUATIONS.update()
                    .where(EVALUATIONS.c.id == evaluation_id, EVALUATIONS.c.status.in_(ACTIVE))
                    .values(job_id=job_id)
                ).rowcount
                > 0
            )

    def pending_evaluations(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return _all(
                conn,
                sa.select(EVALUATIONS)
                .where(EVALUATIONS.c.status == "queued")
                .order_by(EVALUATIONS.c.created_at)
                .limit(min(max(limit, 1), 1000)),
            )

    def reconcile_evaluation_jobs(self, set_id: str | None = None, limit: int = 100) -> int:
        with self._engine.begin() as conn:
            return _reconcile_evaluation_jobs(conn, set_id, limit)

    def due_sets(self, now: datetime, limit: int = 100) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return _all(
                conn,
                sa.select(SETS)
                .where(
                    SETS.c.enabled,
                    SETS.c.next_due_at <= now,
                    sa.exists(sa.select(INDICATORS.c.id).where(INDICATORS.c.set_id == SETS.c.id)),
                )
                .order_by(SETS.c.next_due_at, SETS.c.id)
                .limit(min(max(limit, 1), 1000)),
            )

    def advance_due(self, set_id: str, expected_due: datetime, next_due: datetime) -> bool:
        with self._engine.begin() as conn:
            return (
                conn.execute(
                    SETS.update()
                    .where(SETS.c.id == set_id, SETS.c.next_due_at == expected_due)
                    .values(next_due_at=next_due)
                ).rowcount
                > 0
            )

    def fail_evaluation(
        self, evaluation_id: str, attempt_token: str, error_code: str, message: str | None = None
    ) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            evaluation = _one(conn, sa.select(EVALUATIONS).where(EVALUATIONS.c.id == evaluation_id))
            if evaluation is None or not _lease_current(conn, evaluation["job_id"], attempt_token):
                return None
            return _one(
                conn,
                EVALUATIONS.update()
                .where(
                    EVALUATIONS.c.id == evaluation_id,
                    EVALUATIONS.c.status == "running",
                    EVALUATIONS.c.attempt_token == attempt_token,
                )
                .values(status="failed", error_code=error_code, error_message=message, finished_at=_now())
                .returning(EVALUATIONS),
            )

    def publish_evaluation(
        self,
        evaluation_id: str,
        attempt_token: str,
        expected_revision: int,
        authority_proof: dict[str, Any],
        result: dict[str, Any],
        findings: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            evaluation = _one(conn, sa.select(EVALUATIONS).where(EVALUATIONS.c.id == evaluation_id))
            if evaluation is None:
                return None
            if evaluation["status"] == "succeeded" and evaluation["attempt_token"] == attempt_token:
                return evaluation
            if not _lease_current(conn, evaluation["job_id"], attempt_token):
                return None
            parent = _set_lock(conn, evaluation["set_id"])
            evaluation = _one(conn, sa.select(EVALUATIONS).where(EVALUATIONS.c.id == evaluation_id).with_for_update())
            if evaluation is None or evaluation["attempt_token"] != attempt_token:
                return None
            if evaluation["status"] == "succeeded":
                return evaluation
            if evaluation["status"] != "running":
                return None
            if (
                parent["config_revision"] != expected_revision
                or evaluation["config_revision"] != expected_revision
                or not parent["enabled"]
            ):
                conn.execute(
                    EVALUATIONS.update()
                    .where(EVALUATIONS.c.id == evaluation_id)
                    .values(status="superseded", finished_at=_now())
                )
                return None
            if evaluation["authority_proof"] != authority_proof:
                raise MonitoringConflict("authority_proof_changed")
            allowed = set(conn.execute(sa.select(INDICATORS.c.id).where(INDICATORS.c.set_id == parent["id"])).scalars())
            conn.execute(
                sa.select(FINDINGS.c.id)
                .where(FINDINGS.c.set_id == parent["id"])
                .order_by(FINDINGS.c.id)
                .with_for_update()
            ).all()
            seen: set[str] = set()
            for draft in findings:
                indicator_id = draft["indicator_id"]
                if indicator_id not in allowed or indicator_id in seen:
                    raise ValueError("invalid_finding_indicator")
                seen.add(indicator_id)
                self._publish_finding(conn, parent["id"], evaluation_id, draft)
            published = _one(
                conn,
                EVALUATIONS.update()
                .where(EVALUATIONS.c.id == evaluation_id)
                .values(status="succeeded", result=result, finished_at=_now())
                .returning(EVALUATIONS),
            )
            conn.execute(SETS.update().where(SETS.c.id == parent["id"]).values(current_evaluation_id=evaluation_id))
            return published

    def _publish_finding(self, conn: Connection, set_id: str, evaluation_id: str, draft: dict[str, Any]) -> None:
        current = _one(
            conn, sa.select(FINDINGS).where(FINDINGS.c.indicator_id == draft["indicator_id"]).with_for_update()
        )
        status = draft.get("status", "open")
        if status not in {"open", "resolved"}:
            raise ValueError("invalid_finding_status")
        if current is None and status == "resolved":
            return
        now = _now()
        values = {
            "evaluation_id": evaluation_id,
            "status": status,
            "headline": draft.get("headline", ""),
            "explanation": draft.get("explanation", ""),
            "severity": draft.get("severity", "information"),
            "evidence": draft.get("evidence", []),
            "updated_at": now,
            "resolved_at": now if status == "resolved" else None,
        }
        if current is None:
            conn.execute(
                FINDINGS.insert().values(
                    id=_id("ifinding"),
                    set_id=set_id,
                    indicator_id=draft["indicator_id"],
                    version=1,
                    attention_revision=1,
                    **values,
                )
            )
        else:
            changed = status != current["status"] or bool(draft.get("material_change"))
            conn.execute(
                FINDINGS.update()
                .where(FINDINGS.c.id == current["id"])
                .values(
                    version=current["version"] + 1,
                    attention_revision=current["attention_revision"] + int(changed),
                    **values,
                )
            )

    def get_finding(self, finding_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _one(conn, sa.select(FINDINGS).where(FINDINGS.c.id == finding_id))

    def list_findings(self, set_id: str | None = None, indicator_id: str | None = None) -> list[dict[str, Any]]:
        query = sa.select(FINDINGS).order_by(FINDINGS.c.updated_at.desc(), FINDINGS.c.id)
        if set_id is not None:
            query = query.where(FINDINGS.c.set_id == set_id)
        if indicator_id is not None:
            query = query.where(FINDINGS.c.indicator_id == indicator_id)
        with self._engine.connect() as conn:
            return _all(conn, query)

    def finding_state(self, user_id: str, finding_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return _one(conn, sa.select(STATES).where(STATES.c.user_id == user_id, STATES.c.finding_id == finding_id))

    def _check_finding(self, conn: Connection, finding_id: str, attention_revision: int) -> dict[str, Any]:
        row = _one(conn, sa.select(FINDINGS).where(FINDINGS.c.id == finding_id).with_for_update())
        if row is None:
            raise ValueError("finding_not_found")
        if row["attention_revision"] != attention_revision:
            raise MonitoringConflict("finding_changed", row["attention_revision"])
        return row

    def acknowledge(self, user_id: str, finding_id: str, attention_revision: int) -> dict[str, Any]:
        with self._engine.begin() as conn:
            _notification_lock(conn, user_id, finding_id)
            self._check_finding(conn, finding_id, attention_revision)
            statement = insert(STATES).values(
                user_id=user_id, finding_id=finding_id, acknowledged_revision=attention_revision
            )
            return (
                _one(
                    conn,
                    statement.on_conflict_do_update(
                        index_elements=[STATES.c.user_id, STATES.c.finding_id],
                        set_={
                            "acknowledged_revision": sa.func.greatest(
                                STATES.c.acknowledged_revision, attention_revision
                            ),
                            "updated_at": _now(),
                        },
                    ).returning(STATES),
                )
                or {}
            )

    def snooze(self, user_id: str, finding_id: str, attention_revision: int, until: datetime) -> dict[str, Any]:
        if until.tzinfo is None or until <= _now():
            raise ValueError("future_snooze_required")
        with self._engine.begin() as conn:
            _notification_lock(conn, user_id, finding_id)
            self._check_finding(conn, finding_id, attention_revision)
            statement = insert(STATES).values(
                user_id=user_id, finding_id=finding_id, snoozed_revision=attention_revision, snoozed_until=until
            )
            return (
                _one(
                    conn,
                    statement.on_conflict_do_update(
                        index_elements=[STATES.c.user_id, STATES.c.finding_id],
                        set_={"snoozed_revision": attention_revision, "snoozed_until": until, "updated_at": _now()},
                    ).returning(STATES),
                )
                or {}
            )

    def delivered(self, user_id: str, client_id: str, revisions: list[dict[str, Any]]) -> int:
        with self._engine.begin() as conn:
            count = 0
            for item in sorted(revisions, key=lambda value: value["finding_id"]):
                self._check_finding(conn, item["finding_id"], item["attention_revision"])
                inserted = conn.execute(
                    insert(RECEIPTS)
                    .values(
                        user_id=user_id,
                        client_id=client_id,
                        finding_id=item["finding_id"],
                        attention_revision=item["attention_revision"],
                    )
                    .on_conflict_do_nothing()
                    .returning(RECEIPTS.c.finding_id)
                ).first()
                count += int(inserted is not None)
            return count

    def delivery_receipts(self, user_id: str, client_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            return _all(
                conn, sa.select(RECEIPTS).where(RECEIPTS.c.user_id == user_id, RECEIPTS.c.client_id == client_id)
            )
