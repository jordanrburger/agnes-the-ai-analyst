from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.issue_answer_hold import (
    ACTIVE_STATES,
    OUTCOME_REASONS,
    OUTCOME_STAFF,
    OUTCOME_TIMED_OUT,
    ROUTE_JOB_KIND,
    TIMEOUT_JOB_KIND,
)
from src.issue_duplicates import MOVE_DUPLICATE, duplicate_withdraw_reason
from src.issue_responders import ResponderScope
from src.issue_triage import (
    MOVE_ANSWER_ROUTED,
    MOVE_DECLINE,
    MOVE_FAILED,
    MOVE_REASSIGN,
    MOVE_RELINK,
    MOVE_RESOLVE,
    MOVE_TRIAGE,
    MOVE_UNSURE,
    MOVE_WITHDRAW,
    REASON_REPORTER_ALONE,
    REASON_RESTRICTED,
    REASON_TRACKER_REFUSED,
    REASON_WITHHELD,
    REFUSED_CHANGED,
    REFUSED_DECLINED,
    REFUSED_NOT_TRIAGED,
    REFUSED_RELINK_PENDING,
    REFUSED_RESOLVED,
    REFUSED_SAME,
    REFUSED_WITHDRAW,
    REFUSED_WITHDRAW_PENDING,
    REFUSED_WITHDRAWN,
    WITHDRAW_SEND_GRACE_SECONDS,
    Decline,
    Assigned,
    InitialTriage,
    Reassigned,
    ReassignRefused,
    Responder,
)
from src.models.issue_triage import DEFAULT_RESPONDER_ID, RUBRIC_ROW_ID, TRIAGE_JOB_KIND
from src.repositories.jobs_pg import insert_job_row, notify_job_waiters

logger = logging.getLogger(__name__)

_ACTIVE_HOLD_STATES = ", ".join(f"'{state}'" for state in ACTIVE_STATES)


def answer_held_sql(issue_id: str) -> str:
    return (
        f"EXISTS (SELECT 1 FROM issue_answer_holds h WHERE h.issue_id = {issue_id} "
        f"AND h.state IN ({_ACTIVE_HOLD_STATES}))"
    )


ANSWER_HELD_SQL = answer_held_sql("r.id")

AUTOMATED_COMMENT_SQL = (
    "(c.automated OR EXISTS (SELECT 1 FROM issue_answer_holds h "
    "WHERE h.issue_id = c.issue_id AND h.answer_comment_id = c.id))"
)

NOT_HELD_FROM_TRACKER_SQL = (
    "NOT EXISTS (SELECT 1 FROM issue_triage t WHERE t.issue_id = r.id "
    "AND t.responder_kind IS DISTINCT FROM 'support_tracker') "
    "AND NOT EXISTS (SELECT 1 FROM issue_released_keys k WHERE k.issue_id = r.id) "
    "AND NOT EXISTS (SELECT 1 FROM issue_relinks l WHERE l.issue_id = r.id AND l.answered_at IS NULL) "
    f"AND NOT {ANSWER_HELD_SQL}"
)

KEY_NOT_RELEASED_SQL = (
    "NOT EXISTS (SELECT 1 FROM issue_released_keys k WHERE k.issue_id = r.id AND k.external_key = r.external_key)"
)

TRACKER_HOLDS_SQL = (
    f"((r.external_key IS NOT NULL AND {KEY_NOT_RELEASED_SQL}) "
    "OR EXISTS (SELECT 1 FROM issue_relinks l WHERE l.issue_id = r.id AND l.answered_at IS NULL AND l.error IS NULL) "
    "OR EXISTS (SELECT 1 FROM issue_triage t WHERE t.issue_id = r.id "
    f"AND ((t.responder_kind = 'support_tracker' AND NOT {ANSWER_HELD_SQL}) OR t.state = 'waiting')) "
    "OR (CAST(:bound_after AS timestamptz) IS NOT NULL AND r.external_key IS NULL AND r.external_error IS NULL "
    f"AND r.created_at >= CAST(:bound_after AS timestamptz) AND {NOT_HELD_FROM_TRACKER_SQL}))"
)

RESOLVE_DUE_SQL = "state = 'solved' AND resolve_after <= clock_timestamp()"

RESOLVED_SET_SQL = (
    "status = 'resolved', resolved_at = current_timestamp, resolved_by = :by, resolution_note = :note, "
    "updated_at = current_timestamp, last_activity_at = current_timestamp"
)


def insert_move(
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
    related_issue_id: str | None = None,
) -> str:
    move_id = f"irm_{uuid4().hex[:16]}"
    conn.execute(
        sa.text(
            """INSERT INTO issue_responder_moves
                 (id, issue_id, move, from_responder_id, to_responder_id, to_responder_kind,
                  confidence, reason, actor_id, actor_name, related_issue_id, created_at)
               VALUES (:id, :issue_id, :move, :from_id, :to_id, :to_kind, :confidence, :reason, :actor,
                       :actor_name, :related, clock_timestamp())"""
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
            "related": related_issue_id,
        },
    )
    return move_id


def release_for_withdraw(conn: Connection, issue_id: str, key: str, move_id: str) -> None:
    conn.execute(
        sa.text(
            """INSERT INTO issue_released_keys
                 (issue_id, external_key, cause, move_id, released_at, withdraw_next_attempt_at)
               VALUES (:id, :key, 'withdraw', :move_id, current_timestamp,
                       current_timestamp + make_interval(secs => :grace))"""
        ),
        {"id": issue_id, "key": key, "move_id": move_id, "grace": WITHDRAW_SEND_GRACE_SECONDS},
    )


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
    current = lock_triage(conn, issue_id)
    if current is None:
        return version is None
    if version is not None and current["version"] != version:
        return False
    if current["responder_id"] is not None:
        insert_move(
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
) -> int:
    responder = decline.responder
    version = conn.execute(
        sa.text(
            """INSERT INTO issue_triage (issue_id, state, responder_id, responder_kind, set_at)
               VALUES (:id, 'decided', :responder_id, :responder_kind, current_timestamp)
               ON CONFLICT (issue_id) DO UPDATE SET
                 state = 'decided', responder_id = EXCLUDED.responder_id,
                 responder_kind = EXCLUDED.responder_kind, confidence = NULL,
                 set_at = current_timestamp, set_by = NULL, version = issue_triage.version + 1
               RETURNING version"""
        ),
        {"id": issue_id, "responder_id": responder.id, "responder_kind": responder.kind},
    ).scalar_one()
    move_id = insert_move(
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
    return int(version)


def _enqueue_issue_job(conn: Connection, kind: str, issue_id: str, run_after: datetime | None = None) -> bool:
    from app.worker.registry import job_max_attempts

    return (
        insert_job_row(
            conn,
            kind=kind,
            payload={"issue_id": issue_id},
            priority=0,
            run_after=run_after,
            max_attempts=job_max_attempts(kind),
            idempotency_key=f"{kind}:{issue_id}",
            created_at=datetime.now(UTC),
        )
        is not None
    )


def _start_hold(conn: Connection, issue_id: str) -> Mapping[str, Any] | None:
    row = (
        conn.execute(
            sa.text(
                """INSERT INTO issue_answer_holds (issue_id, connector_id, state, answer_by)
                   SELECT CAST(:id AS varchar), c.id, 'answering', clock_timestamp() + make_interval(mins => c.answer_timeout_minutes)
                     FROM issue_connectors c
                    WHERE c.answers_first AND c.enabled AND EXISTS (
                          SELECT 1 FROM issue_reports r
                           WHERE r.id = CAST(:id AS varchar) AND r.status <> 'resolved' AND r.external_key IS NULL)
                   ON CONFLICT (issue_id) DO NOTHING
                   RETURNING connector_id, answer_by"""
            ),
            {"id": issue_id},
        )
        .mappings()
        .first()
    )
    return dict(row) if row else None


def _request_answer(conn: Connection, issue_id: str, hold: Mapping[str, Any]) -> None:
    from src.repositories import issue_connectors_repo

    issue_connectors_repo().request_answer(conn, issue_id, hold["connector_id"], hold["answer_by"])
    _enqueue_issue_job(conn, TIMEOUT_JOB_KIND, issue_id, hold["answer_by"])


def end_hold(
    conn: Connection,
    issue_id: str,
    *,
    outcome: str,
    route: bool,
    states: tuple[str, ...] = ACTIVE_STATES,
    actor_name: str | None = None,
) -> bool:
    found = conn.execute(
        sa.text("SELECT 1 FROM issue_answer_holds WHERE issue_id = :id AND state = ANY(:states)"),
        {"id": issue_id, "states": list(states)},
    ).first()
    if found is None:
        return False
    current = lock_triage(conn, issue_id)
    ended = conn.execute(
        sa.text(
            "UPDATE issue_answer_holds SET state = :state, outcome = :outcome, ended_at = clock_timestamp() "
            "WHERE issue_id = :id AND state = ANY(:states) RETURNING 1"
        ),
        {"id": issue_id, "state": "routed" if route else "closed", "outcome": outcome, "states": list(states)},
    ).first()
    if ended is None:
        return False
    if current is None or current["responder_id"] is None:
        return True
    reason = OUTCOME_REASONS[outcome]
    redirect = _redirect(conn, issue_id, current) if route else None
    if redirect is not None:
        to, why = redirect
        set_responder(
            conn,
            issue_id,
            current,
            state=current["state"],
            responder=to,
            confidence=None,
            reason=f"{reason}; {why}",
            actor_id=None,
            move=MOVE_ANSWER_ROUTED,
            actor_name=actor_name,
        )
    else:
        move_id = insert_move(
            conn,
            issue_id,
            move=MOVE_ANSWER_ROUTED,
            from_responder_id=None,
            to_id=current["responder_id"],
            to_kind=current["responder_kind"],
            confidence=None,
            reason=reason,
            actor_id=None,
            actor_name=actor_name,
        )
        if route:
            conn.execute(
                sa.text(
                    "SELECT issue_connector_event_write(:id, 'responder.changed', jsonb_build_object("
                    "'move_id', CAST(:move AS text), 'to_responder_id', CAST(:to_id AS text), "
                    "'to_responder_kind', CAST(:to_kind AS text))) "
                    "WHERE EXISTS (SELECT 1 FROM issue_connector_links WHERE issue_id = :id)"
                ),
                {
                    "id": issue_id,
                    "move": move_id,
                    "to_id": current["responder_id"],
                    "to_kind": current["responder_kind"],
                },
            )
    if route:
        _enqueue_issue_job(conn, ROUTE_JOB_KIND, issue_id)
        conn.execute(sa.text("NOTIFY agnes_jobs"))
    return True


def _redirect(conn: Connection, issue_id: str, current: Mapping[str, Any]) -> tuple[Responder, str] | None:
    if current["responder_kind"] == "group" and current["responder_id"] == DEFAULT_RESPONDER_ID:
        return None
    report = (
        conn.execute(
            sa.text(
                "SELECT id, created_at, created_by, created_by_email, source_surface, page_url "
                "FROM issue_reports WHERE id = :id"
            ),
            {"id": issue_id},
        )
        .mappings()
        .first()
    )
    if report is None:
        return None
    row = dict(report)
    from app.services.issue_responders import past_reporter, tracker_refusal
    from src.issue_triage import default_responder, load_rubric, resolve_responder

    try:
        rubric = load_rubric()
        responder = resolve_responder(rubric, current["responder_id"])
        if "support_tracker" in (current["responder_kind"], responder.kind):
            refused = tracker_refusal(row) is not None
            return (default_responder(rubric), REASON_TRACKER_REFUSED) if refused else None
        alone = past_reporter(rubric, responder, row)
        return None if alone is None else (alone, REASON_REPORTER_ALONE)
    except Exception:
        logger.warning("issue %s: could not check where it routes; it routes as triaged", issue_id, exc_info=True)
        return None


def resolve_held(conn: Connection, issue_id: str, *, outcome: str, note: str) -> bool:
    found = conn.execute(
        sa.text("SELECT 1 FROM issue_answer_holds WHERE issue_id = :id AND state = ANY(:states)"),
        {"id": issue_id, "states": list(ACTIVE_STATES)},
    ).first()
    if found is None:
        return False
    lock_triage(conn, issue_id)
    hold = (
        conn.execute(
            sa.text(
                "SELECT h.state, COALESCE(c.name, a.author_display_name) AS answered_by FROM issue_answer_holds h "
                "LEFT JOIN issue_connectors c ON c.id = h.connector_id "
                "LEFT JOIN issue_comments a ON a.id = h.answer_comment_id "
                "WHERE h.issue_id = :id FOR UPDATE OF h"
            ),
            {"id": issue_id},
        )
        .mappings()
        .first()
    )
    if hold is None or hold["state"] not in ACTIVE_STATES:
        return False
    resolved = bool(
        conn.execute(
            sa.text(
                f"UPDATE issue_reports r SET {RESOLVED_SET_SQL} "
                f"WHERE r.id = :id AND r.status <> 'resolved' AND NOT {TRACKER_HOLDS_SQL}"
            ),
            {"id": issue_id, "by": hold["answered_by"], "note": note, "bound_after": None},
        ).rowcount
    )
    conn.execute(
        sa.text(
            "UPDATE issue_answer_holds SET state = :state, outcome = :outcome, ended_at = clock_timestamp() "
            "WHERE issue_id = :id"
        ),
        {
            "id": issue_id,
            "state": "resolved" if resolved else "closed",
            "outcome": outcome if resolved else OUTCOME_STAFF,
        },
    )
    if resolved:
        record_status_move(conn, issue_id, move=MOVE_RESOLVE, reason=OUTCOME_REASONS[outcome])
    return resolved


def _enqueue_triage(conn: Connection, issue_id: str) -> bool:
    return _enqueue_issue_job(conn, TRIAGE_JOB_KIND, issue_id)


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
        insert_move(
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

    def responders_of(self, issue_ids: list[str]) -> dict[str, str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT issue_id, responder_id FROM issue_triage "
                    "WHERE issue_id = ANY(:ids) AND responder_id IS NOT NULL"
                ),
                {"ids": issue_ids},
            ).all()
        return {str(issue_id): str(responder_id) for issue_id, responder_id in rows}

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
                    sa.text(
                        "SELECT m.*, o.number AS related_number FROM issue_responder_moves m "
                        "LEFT JOIN issue_reports o ON o.id = m.related_issue_id "
                        "WHERE m.issue_id = :id ORDER BY m.created_at, m.id"
                    ),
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
                          AND (reason IS NULL OR reason NOT IN (:withheld, :restricted))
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
                    "restricted": REASON_RESTRICTED,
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
        hold: bool = False,
        unheld: tuple[Responder, str] | None = None,
    ) -> Assigned | None:
        with self._engine.begin() as conn:
            current = lock_triage(conn, issue_id)
            if current is None or current["state"] not in from_states:
                return None
            started = _start_hold(conn, issue_id) if hold else None
            if started is None and unheld is not None:
                responder, reason = unheld
            version, _ = set_responder(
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
            if started is not None:
                _request_answer(conn, issue_id, started)
            return Assigned(version, held=started is not None)

    def leave_tracker(self, issue_id: str, *, responder: Responder, reason: str) -> int | None:
        with self._engine.begin() as conn:
            current = lock_triage(conn, issue_id)
            if current is None or current["responder_kind"] != "support_tracker":
                return None
            version, _ = set_responder(
                conn,
                issue_id,
                current,
                state=current["state"],
                responder=responder,
                confidence=None,
                reason=reason,
                actor_id=None,
                move=MOVE_TRIAGE,
            )
            return version

    def answer_hold(self, issue_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM issue_answer_holds WHERE issue_id = :id"), {"id": issue_id})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def time_out_hold(self, issue_id: str) -> bool:
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT 1 FROM issue_reports WHERE id = :id FOR NO KEY UPDATE"), {"id": issue_id})
            return end_hold(conn, issue_id, outcome=OUTCOME_TIMED_OUT, route=True, states=("answering",))

    def overdue_holds(self, *, grace_seconds: int, limit: int) -> list[str]:
        with self._engine.connect() as conn:
            return list(
                conn.execute(
                    sa.text(
                        "SELECT issue_id FROM issue_answer_holds WHERE state = 'answering' "
                        "AND answer_by <= clock_timestamp() - make_interval(secs => :grace) "
                        "ORDER BY answer_by LIMIT :limit"
                    ),
                    {"grace": grace_seconds, "limit": limit},
                ).scalars()
            )

    def overdue_answered(self, *, limit: int) -> list[str]:
        with self._engine.connect() as conn:
            return list(
                conn.execute(
                    sa.text(
                        f"SELECT issue_id FROM issue_answer_holds WHERE {RESOLVE_DUE_SQL} "
                        "ORDER BY resolve_after LIMIT :limit"
                    ),
                    {"limit": limit},
                ).scalars()
            )

    def reassign(
        self,
        issue_id: str,
        *,
        responder: Responder,
        reason: str,
        actor_id: str,
        version: int,
    ) -> Reassigned:
        with self._engine.begin() as conn:
            report = (
                conn.execute(
                    sa.text("SELECT status, external_key FROM issue_reports WHERE id = :id FOR NO KEY UPDATE"),
                    {"id": issue_id},
                )
                .mappings()
                .first()
            )
            current = lock_triage(conn, issue_id) if report is not None else None
            if report is None or current is None or current["state"] == "waiting":
                raise ReassignRefused(REFUSED_NOT_TRIAGED)
            if current["version"] != version:
                raise ReassignRefused(REFUSED_CHANGED)
            if report["status"] == "resolved":
                raise ReassignRefused(REFUSED_RESOLVED)
            key = report["external_key"]
            releases = [
                dict(row)
                for row in conn.execute(
                    sa.text(
                        "SELECT external_key, cause, released_at, withdraw_answered_at, withdraw_error, "
                        "cause = 'withdraw' AND withdraw_outcome IS DISTINCT FROM 'declined' AS fence_old_key "
                        "FROM issue_released_keys WHERE issue_id = :id ORDER BY released_at DESC, external_key "
                        "FOR UPDATE"
                    ),
                    {"id": issue_id},
                ).mappings()
            ]
            relink = next(
                (
                    dict(row)
                    for row in conn.execute(
                        sa.text(
                            "SELECT from_key AS external_key, cause, released_at, error, fence_old_key "
                            "FROM issue_relinks "
                            "WHERE issue_id = :id AND answered_at IS NULL FOR UPDATE"
                        ),
                        {"id": issue_id},
                    ).mappings()
                ),
                None,
            )
            if relink is not None and relink["error"] is None:
                raise ReassignRefused(REFUSED_RELINK_PENDING)
            retries = relink is not None and responder.kind == "support_tracker"
            if (current["responder_id"], current["responder_kind"]) == (responder.id, responder.kind) and not retries:
                raise ReassignRefused(REFUSED_SAME)
            end_hold(conn, issue_id, outcome=OUTCOME_STAFF, route=False)
            if responder.kind == "support_tracker" and report["status"] == "awaiting_customer":
                conn.execute(
                    sa.text(
                        "UPDATE issue_reports SET status = 'open', updated_at = current_timestamp "
                        "WHERE id = :id AND status = 'awaiting_customer'"
                    ),
                    {"id": issue_id},
                )
            source = releases[0] if releases else relink
            if responder.kind == "support_tracker" and source is not None:
                if any(
                    r["cause"] == "withdraw" and r["withdraw_answered_at"] is None and r["withdraw_error"] is None
                    for r in releases
                ):
                    raise ReassignRefused(REFUSED_WITHDRAW_PENDING)
                return self._relink(
                    conn,
                    issue_id,
                    current,
                    source=source,
                    responder=responder,
                    reason=reason,
                    actor_id=actor_id,
                )
            released = next((r["cause"] for r in releases if r["external_key"] == key), None)
            withdraws = bool(key) and responder.kind != "support_tracker" and released is None
            if released is not None and current["responder_kind"] == "support_tracker":
                raise ReassignRefused(REFUSED_WITHDRAWN if released == "withdraw" else REFUSED_DECLINED)
            if withdraws and current["responder_kind"] != "support_tracker":
                raise ReassignRefused(REFUSED_WITHDRAW)
            new_version, move_id = set_responder(
                conn,
                issue_id,
                current,
                state="decided",
                responder=responder,
                confidence=None,
                reason=reason,
                actor_id=actor_id,
                move=MOVE_WITHDRAW if withdraws else MOVE_REASSIGN,
            )
            if not withdraws:
                return Reassigned(new_version)
            release_for_withdraw(conn, issue_id, key, move_id)
            return Reassigned(new_version, withdrawn_key=key)

    @staticmethod
    def _relink(
        conn: Connection,
        issue_id: str,
        current: Mapping[str, Any],
        *,
        source: Mapping[str, Any],
        responder: Responder,
        reason: str,
        actor_id: str,
    ) -> Reassigned:
        from_key = str(source["external_key"])
        conn.execute(sa.text("DELETE FROM issue_released_keys WHERE issue_id = :id"), {"id": issue_id})
        conn.execute(
            sa.text("DELETE FROM issue_relinks WHERE issue_id = :id AND answered_at IS NULL AND from_key <> :key"),
            {"id": issue_id, "key": from_key},
        )
        new_version, move_id = set_responder(
            conn,
            issue_id,
            current,
            state="decided",
            responder=responder,
            confidence=None,
            reason=reason,
            actor_id=actor_id,
            move=MOVE_RELINK,
        )
        conn.execute(
            sa.text(
                """INSERT INTO issue_relinks
                     (issue_id, from_key, cause, released_at, fence_old_key, move_id, relinked_at, next_attempt_at)
                   VALUES (:id, :key, :cause, :released_at, :fence, :move_id, current_timestamp,
                           current_timestamp + make_interval(secs => :grace))
                   ON CONFLICT (issue_id, from_key) DO UPDATE SET
                     cause = EXCLUDED.cause, released_at = EXCLUDED.released_at,
                     fence_old_key = EXCLUDED.fence_old_key, move_id = EXCLUDED.move_id,
                     relinked_at = EXCLUDED.relinked_at, attempts = 0, next_attempt_at = EXCLUDED.next_attempt_at,
                     answered_at = NULL, answered_key = NULL, error = NULL"""
            ),
            {
                "id": issue_id,
                "key": from_key,
                "cause": source["cause"],
                "released_at": source["released_at"],
                "fence": bool(source["fence_old_key"]),
                "move_id": move_id,
                "grace": WITHDRAW_SEND_GRACE_SECONDS,
            },
        )
        return Reassigned(new_version, relinked_key=from_key)

    def withdraw_unlinked_ticket(self, issue_id: str, key: str) -> bool:
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT 1 FROM issue_reports WHERE id = :id FOR NO KEY UPDATE"), {"id": issue_id})
            current = lock_triage(conn, issue_id)
            if current is None or current["responder_kind"] in (None, "support_tracker"):
                return False
            move_id = conn.execute(
                sa.text(
                    "SELECT id FROM issue_responder_moves WHERE issue_id = :id ORDER BY created_at DESC, id DESC LIMIT 1"
                ),
                {"id": issue_id},
            ).scalar()
            if move_id is None:
                return False
            return bool(
                conn.execute(
                    sa.text(
                        """INSERT INTO issue_released_keys
                             (issue_id, external_key, cause, move_id, released_at, withdraw_next_attempt_at)
                           VALUES (:id, :key, 'withdraw', :move_id, current_timestamp, current_timestamp)
                           ON CONFLICT (issue_id, external_key) DO NOTHING"""
                    ),
                    {"id": issue_id, "key": key, "move_id": move_id},
                ).rowcount
            )

    def has_duplicates(self, issue_id: str) -> bool:
        with self._engine.connect() as conn:
            return (
                conn.execute(
                    sa.text("SELECT 1 FROM issue_duplicates WHERE original_id = :id LIMIT 1"), {"id": issue_id}
                ).first()
                is not None
            )

    def key_released(self, issue_id: str, key: str) -> bool:
        with self._engine.connect() as conn:
            return (
                conn.execute(
                    sa.text("SELECT 1 FROM issue_released_keys WHERE issue_id = :id AND external_key = :key"),
                    {"id": issue_id, "key": key},
                ).first()
                is not None
            )

    def latest_release(self, issue_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT cause, withdraw_answered_at, withdraw_error FROM issue_released_keys "
                        "WHERE issue_id = :id ORDER BY released_at DESC LIMIT 1"
                    ),
                    {"id": issue_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def held_off_tracker(self, issue_id: str) -> bool:
        with self._engine.connect() as conn:
            return bool(
                conn.execute(
                    sa.text(
                        "SELECT EXISTS (SELECT 1 FROM issue_released_keys WHERE issue_id = :id) "
                        "OR EXISTS (SELECT 1 FROM issue_relinks WHERE issue_id = :id AND answered_at IS NULL) "
                        f"OR {answer_held_sql(':id')}"
                    ),
                    {"id": issue_id},
                ).scalar()
            )

    def relink(self, issue_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT from_key, relinked_at, answered_at, answered_key, error FROM issue_relinks "
                        "WHERE issue_id = :id ORDER BY relinked_at DESC LIMIT 1"
                    ),
                    {"id": issue_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def pending_relink(self, issue_id: str) -> dict[str, Any] | None:
        return next(iter(self._pending_relinks("l.issue_id = :id", {"id": issue_id}, 1)), None)

    def list_pending_relinks(self, *, limit: int = 20) -> list[dict[str, Any]]:
        return self._pending_relinks("l.next_attempt_at <= current_timestamp", {}, max(1, min(int(limit), 200)))

    def _pending_relinks(self, where: str, params: dict[str, Any], limit: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"""SELECT l.issue_id, l.from_key, r.number AS issue_number, u.name AS actor_name
                          FROM issue_relinks l
                          JOIN issue_reports r ON r.id = l.issue_id
                          JOIN issue_responder_moves m ON m.id = l.move_id
                          LEFT JOIN users u ON u.id = m.actor_id
                         WHERE l.answered_at IS NULL AND l.error IS NULL AND {where}
                         ORDER BY l.next_attempt_at, l.relinked_at
                         LIMIT :limit"""
                ),
                {**params, "limit": limit},
            ).mappings()
            return [dict(row) for row in rows]

    def record_failed_relink_send(self, issue_id: str, from_key: str, *, base_seconds: int, max_seconds: int) -> int:
        with self._engine.begin() as conn:
            attempts = conn.execute(
                sa.text(
                    """UPDATE issue_relinks
                          SET attempts = attempts + 1,
                              next_attempt_at = current_timestamp + make_interval(
                                secs => LEAST(:max, :base * (2 ^ LEAST(attempts, 12))))
                        WHERE issue_id = :id AND from_key = :key AND answered_at IS NULL
                    RETURNING attempts"""
                ),
                {"id": issue_id, "key": from_key, "base": max(1, int(base_seconds)), "max": max(1, int(max_seconds))},
            ).scalar()
        return int(attempts or 0)

    def mark_relink_error(self, issue_id: str, from_key: str, *, error: str) -> bool:
        with self._engine.begin() as conn:
            return bool(
                conn.execute(
                    sa.text(
                        """UPDATE issue_relinks SET error = :error, next_attempt_at = NULL
                            WHERE issue_id = :id AND from_key = :key AND answered_at IS NULL"""
                    ),
                    {"id": issue_id, "key": from_key, "error": error},
                ).rowcount
            )

    def withdrawal(self, issue_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"""SELECT {_WITHDRAW_COLUMNS} FROM issue_released_keys k
                             WHERE k.issue_id = :id AND k.cause = 'withdraw'
                             ORDER BY k.released_at DESC LIMIT 1"""
                    ),
                    {"id": issue_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def pending_withdrawal(self, issue_id: str) -> dict[str, Any] | None:
        return next(iter(self._pending_withdrawals("k.issue_id = :id", {"id": issue_id}, 1)), None)

    def list_pending_withdrawals(self, *, limit: int = 20) -> list[dict[str, Any]]:
        return self._pending_withdrawals(
            "k.withdraw_next_attempt_at <= current_timestamp", {}, max(1, min(int(limit), 200))
        )

    def _pending_withdrawals(self, where: str, params: dict[str, Any], limit: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"""SELECT {_WITHDRAW_COLUMNS}, r.number AS issue_number, m.move, m.reason,
                               o.number AS original_number, o.external_key AS original_key, u.name AS actor_name
                          FROM issue_released_keys k
                          JOIN issue_reports r ON r.id = k.issue_id
                          JOIN issue_responder_moves m ON m.id = k.move_id
                          LEFT JOIN issue_reports o ON o.id = m.related_issue_id
                          LEFT JOIN users u ON u.id = m.actor_id
                         WHERE k.cause = 'withdraw' AND k.withdraw_answered_at IS NULL
                           AND k.withdraw_error IS NULL AND {where}
                         ORDER BY k.withdraw_next_attempt_at, k.released_at
                         LIMIT :limit"""
                ),
                {**params, "limit": limit},
            ).mappings()
            return [_with_withdraw_reason(dict(row)) for row in rows]

    def record_failed_withdraw_send(self, issue_id: str, key: str, *, base_seconds: int, max_seconds: int) -> int:
        with self._engine.begin() as conn:
            attempts = conn.execute(
                sa.text(
                    """UPDATE issue_released_keys
                          SET withdraw_attempts = withdraw_attempts + 1,
                              withdraw_next_attempt_at = current_timestamp + make_interval(
                                secs => LEAST(:max, :base * (2 ^ LEAST(withdraw_attempts, 12))))
                        WHERE issue_id = :id AND external_key = :key AND cause = 'withdraw'
                          AND withdraw_answered_at IS NULL
                    RETURNING withdraw_attempts"""
                ),
                {"id": issue_id, "key": key, "base": max(1, int(base_seconds)), "max": max(1, int(max_seconds))},
            ).scalar()
        return int(attempts or 0)

    def mark_withdraw_error(self, issue_id: str, key: str, *, error: str) -> bool:
        with self._engine.begin() as conn:
            return bool(
                conn.execute(
                    sa.text(
                        """UPDATE issue_released_keys SET withdraw_error = :error
                            WHERE issue_id = :id AND external_key = :key AND cause = 'withdraw'
                              AND withdraw_answered_at IS NULL"""
                    ),
                    {"id": issue_id, "key": key, "error": error},
                ).rowcount
            )


_WITHDRAW_COLUMNS = (
    "k.issue_id, k.external_key, k.released_at, k.withdraw_answered_at, k.withdraw_outcome, k.withdraw_error"
)


def _with_withdraw_reason(row: dict[str, Any]) -> dict[str, Any]:
    move, number, key = row.pop("move"), row.pop("original_number"), row.pop("original_key")
    if move == MOVE_DUPLICATE and number is not None:
        row["reason"] = duplicate_withdraw_reason(int(number), key, row["reason"])
    return row


def lock_triage(conn: Connection, issue_id: str) -> Mapping[str, Any] | None:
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


def set_responder(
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
    related_issue_id: str | None = None,
    actor_name: str | None = None,
) -> tuple[int, str]:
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
    move_id = insert_move(
        conn,
        issue_id,
        move=move,
        from_responder_id=current["responder_id"],
        to_id=responder.id,
        to_kind=responder.kind,
        confidence=confidence,
        reason=reason,
        actor_id=actor_id,
        actor_name=actor_name,
        related_issue_id=related_issue_id,
    )
    return version, move_id


def responder_scope_sql(scope: ResponderScope) -> tuple[str, dict[str, Any]]:
    where = (
        f"NOT {ANSWER_HELD_SQL} AND EXISTS (SELECT 1 FROM issue_triage t WHERE t.issue_id = r.id AND ((t.responder_kind = 'group' "
        "AND (t.responder_id = ANY(:scope_ids)"
        + (" OR NOT (t.responder_id = ANY(:scope_rubric_ids))" if scope.takes_unknown else "")
        + "))"
        + (" OR t.responder_kind = 'support_tracker'" if scope.takes_tracker else "")
        + "))"
    )
    params: dict[str, Any] = {"scope_ids": sorted(scope.responder_ids)}
    if scope.takes_unknown:
        params["scope_rubric_ids"] = sorted(scope.rubric_ids)
    return where, params
