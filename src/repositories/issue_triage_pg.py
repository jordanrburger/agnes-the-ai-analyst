from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.issue_responders import ResponderScope
from src.issue_triage import (
    MOVE_DECLINE,
    MOVE_FAILED,
    MOVE_REASSIGN,
    MOVE_TRIAGE,
    MOVE_UNSURE,
    REASON_WITHHELD,
    REFUSED_CHANGED,
    REFUSED_NOT_TRIAGED,
    REFUSED_RESOLVED,
    REFUSED_SAME,
    REFUSED_WITHDRAW,
    Decline,
    InitialTriage,
    ReassignRefused,
    Responder,
)
from src.models.issue_triage import RUBRIC_ROW_ID, TRIAGE_JOB_KIND
from src.repositories.jobs_pg import insert_job_row, notify_job_waiters

NOT_HELD_FROM_TRACKER_SQL = (
    "NOT EXISTS (SELECT 1 FROM issue_triage t WHERE t.issue_id = r.id "
    "AND t.responder_kind IS DISTINCT FROM 'support_tracker') "
    "AND NOT EXISTS (SELECT 1 FROM issue_released_keys k WHERE k.issue_id = r.id)"
)


def _insert_move(
    conn: Connection,
    issue_id: str,
    *,
    move: str,
    from_responder_id: str | None,
    to_id: str,
    to_kind: str,
    confidence: float | None,
    reason: str | None,
    actor_id: str | None,
    actor_name: str | None = None,
) -> str:
    move_id = f"irm_{uuid4().hex[:16]}"
    conn.execute(
        sa.text(
            """INSERT INTO issue_responder_moves
                 (id, issue_id, move, from_responder_id, to_responder_id, to_responder_kind,
                  confidence, reason, actor_id, actor_name, created_at)
               VALUES (:id, :issue_id, :move, :from_id, :to_id, :to_kind, :confidence, :reason, :actor,
                       :actor_name, current_timestamp)"""
        ),
        {
            "id": move_id,
            "issue_id": issue_id,
            "move": move,
            "from_id": from_responder_id,
            "to_id": to_id,
            "to_kind": to_kind,
            "confidence": confidence,
            "reason": reason,
            "actor": actor_id,
            "actor_name": actor_name,
        },
    )
    return move_id


def tracker_triage(conn: Connection, issue_id: str) -> tuple[bool, str | None]:
    row = conn.execute(
        sa.text("SELECT responder_kind, responder_id FROM issue_triage WHERE issue_id = :id FOR UPDATE"),
        {"id": issue_id},
    ).first()
    if row is None:
        return True, None
    return row[0] in (None, "support_tracker"), row[1]


def record_status_move(
    conn: Connection,
    issue_id: str,
    *,
    move: str,
    actor_id: str | None = None,
    version: int | None = None,
    reason: str | None = None,
) -> bool:
    current = _lock_triage(conn, issue_id)
    if current is None:
        return version is None
    if version is not None and current["version"] != version:
        return False
    if current["responder_id"] is not None:
        _insert_move(
            conn,
            issue_id,
            move=move,
            from_responder_id=None,
            to_id=current["responder_id"],
            to_kind=current["responder_kind"],
            confidence=None,
            reason=reason,
            actor_id=actor_id,
        )
    return True


def record_decline(
    conn: Connection, issue_id: str, key: str, decline: Decline, *, from_responder_id: str | None
) -> None:
    responder = decline.responder
    conn.execute(
        sa.text(
            """INSERT INTO issue_triage (issue_id, state, responder_id, responder_kind, set_at)
               VALUES (:id, 'decided', :responder_id, :responder_kind, current_timestamp)
               ON CONFLICT (issue_id) DO UPDATE SET
                 state = 'decided', responder_id = EXCLUDED.responder_id,
                 responder_kind = EXCLUDED.responder_kind, confidence = NULL,
                 set_at = current_timestamp, set_by = NULL, version = issue_triage.version + 1"""
        ),
        {"id": issue_id, "responder_id": responder.id, "responder_kind": responder.kind},
    )
    move_id = _insert_move(
        conn,
        issue_id,
        move=MOVE_DECLINE,
        from_responder_id=from_responder_id,
        to_id=responder.id,
        to_kind=responder.kind,
        confidence=None,
        reason=decline.reason,
        actor_id=None,
        actor_name=decline.by,
    )
    conn.execute(
        sa.text(
            """INSERT INTO issue_released_keys (issue_id, external_key, cause, move_id, released_at)
               VALUES (:id, :key, 'decline', :move_id, :at)
               ON CONFLICT (issue_id, external_key) DO NOTHING"""
        ),
        {"id": issue_id, "key": key, "move_id": move_id, "at": decline.at},
    )


def _max_attempts() -> int:
    from app.worker.registry import job_max_attempts

    return job_max_attempts(TRIAGE_JOB_KIND)


def _enqueue_triage(conn: Connection, issue_id: str) -> bool:
    return (
        insert_job_row(
            conn,
            kind=TRIAGE_JOB_KIND,
            payload={"issue_id": issue_id},
            priority=0,
            run_after=None,
            max_attempts=_max_attempts(),
            idempotency_key=f"{TRIAGE_JOB_KIND}:{issue_id}",
            created_at=datetime.now(UTC),
        )
        is not None
    )


def write_initial_triage(conn: Connection, issue_id: str, plan: InitialTriage) -> None:
    responder = plan.responder
    conn.execute(
        sa.text(
            """INSERT INTO issue_triage (issue_id, state, responder_id, responder_kind, set_at)
               VALUES (:issue_id, :state, :responder_id, :responder_kind, current_timestamp)"""
        ),
        {
            "issue_id": issue_id,
            "state": plan.state,
            "responder_id": responder.id if responder else None,
            "responder_kind": responder.kind if responder else None,
        },
    )
    if responder is not None:
        _insert_move(
            conn,
            issue_id,
            move=MOVE_TRIAGE,
            from_responder_id=None,
            to_id=responder.id,
            to_kind=responder.kind,
            confidence=None,
            reason=plan.reason,
            actor_id=None,
        )
    if plan.state == "waiting":
        _enqueue_triage(conn, issue_id)


class IssueTriagePgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def get_rubric(self) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM issue_triage_rubric WHERE id = :id"), {"id": RUBRIC_ROW_ID})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def save_rubric(
        self,
        *,
        responders: list[dict[str, Any]],
        coordinators_group_id: str | None,
        enabled: bool,
        updated_by: str | None,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        """INSERT INTO issue_triage_rubric
                             (id, responders, coordinators_group_id, enabled, enabled_at, updated_at, updated_by)
                           VALUES (:id, CAST(:responders AS jsonb), :coordinators, :enabled,
                                   CASE WHEN :enabled THEN current_timestamp END, current_timestamp, :by)
                           ON CONFLICT (id) DO UPDATE SET
                             responders = EXCLUDED.responders,
                             coordinators_group_id = EXCLUDED.coordinators_group_id,
                             enabled = EXCLUDED.enabled,
                             enabled_at = CASE
                               WHEN NOT EXCLUDED.enabled THEN NULL
                               WHEN issue_triage_rubric.enabled THEN issue_triage_rubric.enabled_at
                               ELSE current_timestamp
                             END,
                             updated_at = EXCLUDED.updated_at,
                             updated_by = EXCLUDED.updated_by
                           RETURNING *"""
                    ),
                    {
                        "id": RUBRIC_ROW_ID,
                        "responders": json.dumps(responders),
                        "coordinators": coordinators_group_id,
                        "enabled": bool(enabled),
                        "by": updated_by,
                    },
                )
                .mappings()
                .one()
            )
        return dict(row)

    def get(self, issue_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM issue_triage WHERE issue_id = :id"), {"id": issue_id})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def has_released(self, issue_id: str) -> bool:
        with self._engine.connect() as conn:
            return (
                conn.execute(
                    sa.text("SELECT 1 FROM issue_released_keys WHERE issue_id = :id LIMIT 1"), {"id": issue_id}
                ).first()
                is not None
            )

    def reopen_items_closed_while_off(self, *, kind: str, resolution: str) -> int:
        with self._engine.begin() as conn:
            return int(
                conn.execute(
                    sa.text(
                        """UPDATE notifications n
                              SET resolved_at = NULL, resolution = NULL, resolved_by = NULL, read_at = NULL,
                                  created_at = now()
                             FROM issue_triage t
                             JOIN issue_reports r ON r.id = t.issue_id
                            WHERE n.kind = :kind AND n.resolved_at IS NOT NULL AND n.resolution = :resolution
                              AND n.target_id = t.issue_id
                              AND n.event_key = :kind || ':' || t.issue_id || ':' || t.version
                              AND t.responder_kind = 'group' AND r.status <> 'resolved'"""
                    ),
                    {"kind": kind, "resolution": resolution},
                ).rowcount
                or 0
            )

    def list_moves(self, issue_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text("SELECT * FROM issue_responder_moves WHERE issue_id = :id ORDER BY created_at, id"),
                    {"id": issue_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def count_triage_moves(self, *, within_seconds: int) -> dict[str, int]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """SELECT move, count(*) FROM issue_responder_moves
                        WHERE actor_id IS NULL AND move IN (:triage, :unsure, :failed)
                          AND reason IS DISTINCT FROM :withheld
                          AND created_at > GREATEST(
                                current_timestamp - make_interval(secs => :within),
                                (SELECT updated_at FROM issue_triage_rubric WHERE id = :rubric))
                        GROUP BY move"""
                ),
                {
                    "within": within_seconds,
                    "triage": MOVE_TRIAGE,
                    "unsure": MOVE_UNSURE,
                    "failed": MOVE_FAILED,
                    "withheld": REASON_WITHHELD,
                    "rubric": RUBRIC_ROW_ID,
                },
            ).all()
        return {move: count for move, count in rows}

    def ensure_waiting(self, issue_id: str) -> bool:
        with self._engine.begin() as conn:
            inserted = conn.execute(
                sa.text(
                    """INSERT INTO issue_triage (issue_id, state, set_at)
                       VALUES (:id, 'waiting', current_timestamp)
                       ON CONFLICT (issue_id) DO NOTHING
                       RETURNING issue_id"""
                ),
                {"id": issue_id},
            ).first()
            if inserted is None:
                return False
            _enqueue_triage(conn, issue_id)
        notify_job_waiters(self._engine)
        return True

    def requeue_stale_waiting(self, *, older_than_seconds: int, limit: int = 100) -> int:
        with self._engine.begin() as conn:
            ids = list(
                conn.execute(
                    sa.text(
                        """SELECT issue_id FROM issue_triage
                            WHERE state = 'waiting'
                              AND set_at <= current_timestamp - make_interval(secs => :age)
                            ORDER BY set_at
                            LIMIT :limit"""
                    ),
                    {"age": older_than_seconds, "limit": limit},
                ).scalars()
            )
            queued = 0
            for issue_id in ids:
                if _enqueue_triage(conn, issue_id):
                    queued += 1
        if queued:
            notify_job_waiters(self._engine)
        return queued

    def release_waiting(self, issue_id: str) -> bool:
        with self._engine.begin() as conn:
            gone = conn.execute(
                sa.text("DELETE FROM issue_triage WHERE issue_id = :id AND state = 'waiting' RETURNING issue_id"),
                {"id": issue_id},
            ).first()
        return gone is not None

    def assign(
        self,
        issue_id: str,
        *,
        state: str,
        responder: Responder,
        confidence: float | None,
        reason: str | None,
        actor_id: str | None,
        move: str,
        from_states: tuple[str, ...],
    ) -> int | None:
        with self._engine.begin() as conn:
            current = _lock_triage(conn, issue_id)
            if current is None or current["state"] not in from_states:
                return None
            return _set_responder(
                conn,
                issue_id,
                current,
                state=state,
                responder=responder,
                confidence=confidence,
                reason=reason,
                actor_id=actor_id,
                move=move,
            )

    def reassign(self, issue_id: str, *, responder: Responder, reason: str, actor_id: str, version: int) -> int:
        with self._engine.begin() as conn:
            report = (
                conn.execute(
                    sa.text("SELECT status, external_key FROM issue_reports WHERE id = :id FOR NO KEY UPDATE"),
                    {"id": issue_id},
                )
                .mappings()
                .first()
            )
            current = _lock_triage(conn, issue_id) if report is not None else None
            if report is None or current is None or current["state"] == "waiting":
                raise ReassignRefused(REFUSED_NOT_TRIAGED)
            if current["version"] != version:
                raise ReassignRefused(REFUSED_CHANGED)
            if report["status"] == "resolved":
                raise ReassignRefused(REFUSED_RESOLVED)
            if current["responder_id"] == responder.id:
                raise ReassignRefused(REFUSED_SAME)
            if report["external_key"] and responder.kind != "support_tracker":
                raise ReassignRefused(REFUSED_WITHDRAW)
            return _set_responder(
                conn,
                issue_id,
                current,
                state="decided",
                responder=responder,
                confidence=None,
                reason=reason,
                actor_id=actor_id,
                move=MOVE_REASSIGN,
            )


def _lock_triage(conn: Connection, issue_id: str) -> Mapping[str, Any] | None:
    row = (
        conn.execute(
            sa.text(
                "SELECT state, responder_id, responder_kind, version FROM issue_triage WHERE issue_id = :id FOR UPDATE"
            ),
            {"id": issue_id},
        )
        .mappings()
        .first()
    )
    return dict(row) if row else None


def _set_responder(
    conn: Connection,
    issue_id: str,
    current: Mapping[str, Any],
    *,
    state: str,
    responder: Responder,
    confidence: float | None,
    reason: str | None,
    actor_id: str | None,
    move: str,
) -> int:
    version = int(current["version"]) + 1
    conn.execute(
        sa.text(
            """UPDATE issue_triage
                  SET state = :state, responder_id = :responder_id, responder_kind = :responder_kind,
                      confidence = :confidence, set_at = current_timestamp, set_by = :actor, version = :version
                WHERE issue_id = :id"""
        ),
        {
            "id": issue_id,
            "state": state,
            "responder_id": responder.id,
            "responder_kind": responder.kind,
            "confidence": confidence,
            "actor": actor_id,
            "version": version,
        },
    )
    _insert_move(
        conn,
        issue_id,
        move=move,
        from_responder_id=current["responder_id"],
        to_id=responder.id,
        to_kind=responder.kind,
        confidence=confidence,
        reason=reason,
        actor_id=actor_id,
    )
    return version


def responder_scope_sql(scope: ResponderScope) -> tuple[str, dict[str, Any]]:
    where = (
        "EXISTS (SELECT 1 FROM issue_triage t WHERE t.issue_id = r.id AND t.responder_kind = 'group' "
        "AND (t.responder_id = ANY(:scope_ids)"
        + (" OR NOT (t.responder_id = ANY(:scope_rubric_ids))" if scope.takes_unknown else "")
        + "))"
    )
    params: dict[str, Any] = {"scope_ids": sorted(scope.responder_ids)}
    if scope.takes_unknown:
        params["scope_rubric_ids"] = sorted(scope.rubric_ids)
    return where, params
