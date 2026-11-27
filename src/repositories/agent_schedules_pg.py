"""Postgres-backed repository for ``agent_schedules`` (v119, agent schedules).

Mirrors ``src/repositories/agent_schedules.py`` (the DuckDB impl) on the
``AgentSchedulesRepository`` public surface. Cross-engine parity is covered
by ``tests/db_pg/test_agent_schedules_contract.py``.

``response_format`` (``migrations/versions/0164_sched_response_format.py``)
is the one column this side has and the DuckDB sibling does
not — a genuine schema change on an existing pre-A3 pair is still
Postgres-only under the A3 ratchet (``CLAUDE.md`` -> "Dual-backend
discipline"). Written with ``json.dumps``/read with ``json.loads`` rather
than handed to SQLAlchemy's JSON type directly, matching
``src/repositories/agent_runs_pg.py``'s ``outcome_json`` handling — both
repos read via raw ``sa.text(...)`` + ``mappings()`` rather than the ORM.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, Dict, List, Optional

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_UPDATABLE = frozenset({"name", "schedule", "prompt", "enabled", "response_format", "timezone"})


class ScheduleConflict(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def schedules_lock_key(agent_id: str) -> str:
    return f"agent-schedules:{agent_id}"


def lock_schedule_on(conn: Any, schedule_id: str, expected_revision: Optional[int]) -> Dict[str, Any]:
    row = (
        conn.execute(sa.text("SELECT * FROM agent_schedules WHERE id = :id FOR UPDATE"), {"id": schedule_id})
        .mappings()
        .first()
    )
    if row is None:
        raise ScheduleConflict("schedule_changed" if expected_revision is not None else "schedule_not_found")
    if expected_revision is not None and int(row["config_revision"]) != int(expected_revision):
        raise ScheduleConflict("schedule_changed")
    return dict(row)


def update_on(
    conn: Any,
    schedule_id: str,
    fields: Dict[str, Any],
    *,
    reanchor_at: Optional[datetime] = None,
    reanchor_on_cadence_change: bool = False,
    expected_revision: Optional[int] = None,
) -> None:
    bad = set(fields) - _UPDATABLE
    if bad:
        raise ValueError(f"cannot update non-whitelisted field(s): {sorted(bad)}")
    if not fields:
        return
    head = conn.execute(sa.text("SELECT agent_id FROM agent_schedules WHERE id = :id"), {"id": schedule_id}).first()
    if head is None:
        raise ScheduleConflict("schedule_changed" if expected_revision is not None else "schedule_not_found")
    conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": schedules_lock_key(head[0])})
    current = lock_schedule_on(conn, schedule_id, expected_revision)
    if "name" in fields:
        taken = conn.execute(
            sa.text("SELECT 1 FROM agent_schedules WHERE agent_id = :a AND name = :n AND id <> :id"),
            {"a": current["agent_id"], "n": fields["name"], "id": schedule_id},
        ).first()
        if taken is not None:
            raise ScheduleConflict("name_taken")
    params: Dict[str, Any] = dict(fields)
    set_clauses = []
    for col in fields:
        if col == "response_format":
            set_clauses.append("response_format = CAST(:response_format AS JSON)")
            params["response_format"] = (
                json.dumps(params["response_format"]) if params["response_format"] is not None else None
            )
        else:
            set_clauses.append(f"{col} = :{col}")
    if reanchor_on_cadence_change and (
        ("schedule" in fields and fields["schedule"] != current["schedule"])
        or ("timezone" in fields and (fields["timezone"] or "UTC") != (current.get("timezone") or "UTC"))
    ):
        reanchor_at = datetime.now(UTC)
    if reanchor_at is not None:
        set_clauses.append("last_run_at = :reanchor_at")
        params["reanchor_at"] = reanchor_at
    set_clauses.append("config_revision = config_revision + 1")
    set_clauses.append("updated_at = :updated_at")
    params["updated_at"] = datetime.now(UTC)
    params["id"] = schedule_id
    conn.execute(sa.text(f"UPDATE agent_schedules SET {', '.join(set_clauses)} WHERE id = :id"), params)


def delete_on(conn: Any, schedule_id: str, expected_revision: Optional[int] = None) -> bool:
    head = conn.execute(sa.text("SELECT agent_id FROM agent_schedules WHERE id = :id"), {"id": schedule_id}).first()
    if head is None:
        if expected_revision is not None:
            raise ScheduleConflict("schedule_changed")
        return False
    conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": schedules_lock_key(head[0])})
    lock_schedule_on(conn, schedule_id, expected_revision)
    conn.execute(sa.text("DELETE FROM agent_schedules WHERE id = :id"), {"id": schedule_id})
    return True


def insert_within_cap_on(
    conn: Any,
    cap: int,
    *,
    id: str,
    agent_id: str,
    name: str,
    schedule: str,
    prompt: str,
    enabled: bool = True,
    response_format: Optional[Dict[str, Any]] = None,
    timezone: Optional[str] = None,
    home_session_id: Optional[str] = None,
) -> str:
    conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": schedules_lock_key(agent_id)})
    count = conn.execute(
        sa.text("SELECT COUNT(*) FROM agent_schedules WHERE agent_id = :agent_id"), {"agent_id": agent_id}
    ).scalar_one()
    if int(count) >= cap:
        return "limit"
    taken = conn.execute(
        sa.text("SELECT 1 FROM agent_schedules WHERE agent_id = :agent_id AND name = :name"),
        {"agent_id": agent_id, "name": name},
    ).first()
    if taken is not None:
        return "name_taken"
    now = datetime.now(UTC)
    conn.execute(
        sa.text(
            """
            INSERT INTO agent_schedules
              (id, agent_id, name, schedule, prompt, enabled, response_format, timezone, home_session_id,
               last_run_at, created_at, updated_at)
            VALUES
              (:id, :agent_id, :name, :schedule, :prompt, :enabled,
               CAST(:response_format AS JSON), :timezone, :home_session_id, :now, :now, :now)
            """
        ),
        {
            "id": id,
            "agent_id": agent_id,
            "name": name,
            "schedule": schedule,
            "prompt": prompt,
            "enabled": enabled,
            "response_format": json.dumps(response_format) if response_format is not None else None,
            "timezone": timezone,
            "home_session_id": home_session_id,
            "now": now,
        },
    )
    return "created"


def _decode(row: Any) -> Optional[Dict[str, Any]]:
    if row is None:
        return None
    d = dict(row)
    fmt = d.get("response_format")
    if isinstance(fmt, str):
        # Normally round-trips as a dict already (PG JSON column); decode
        # defensively in case a hand-written backfill left it as text — same
        # rationale as agent_runs_pg.py's _decode for outcome_json.
        try:
            d["response_format"] = json.loads(fmt)
        except (TypeError, ValueError):
            d["response_format"] = None
    return d


class AgentSchedulesPgRepository:
    """Postgres twin of ``AgentSchedulesRepository``."""

    def __init__(self, engine: Engine):
        self._engine = engine

    def create(
        self,
        id: str,
        agent_id: str,
        name: str,
        schedule: str,
        prompt: str,
        enabled: bool = True,
        response_format: Optional[Dict[str, Any]] = None,
        timezone: Optional[str] = None,
    ) -> None:
        # last_run_at stamped at creation — cadence anchors here, no
        # immediate catch-up fire for a brand-new row. Mirrors the DuckDB
        # sibling; see its create() comment for the rationale.
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO agent_schedules
                      (id, agent_id, name, schedule, prompt, enabled, response_format, timezone,
                       last_run_at, created_at, updated_at)
                    VALUES
                      (:id, :agent_id, :name, :schedule, :prompt, :enabled,
                       CAST(:response_format AS JSON), :timezone, :last_run_at, :created_at, :updated_at)
                    """
                ),
                {
                    "id": id,
                    "agent_id": agent_id,
                    "name": name,
                    "schedule": schedule,
                    "prompt": prompt,
                    "enabled": enabled,
                    "response_format": json.dumps(response_format) if response_format is not None else None,
                    "timezone": timezone,
                    "last_run_at": now,
                    "created_at": now,
                    "updated_at": now,
                },
            )

    def create_within_cap(self, cap: int, **fields: Any) -> str:
        with self._engine.begin() as conn:
            return insert_within_cap_on(conn, cap, **fields)

    def get(self, id: str) -> Optional[Dict[str, Any]]:
        with self._engine.connect() as conn:
            row = conn.execute(sa.text("SELECT * FROM agent_schedules WHERE id = :id"), {"id": id}).mappings().first()
        return _decode(row)

    def get_by_name(self, agent_id: str, name: str) -> Optional[Dict[str, Any]]:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM agent_schedules WHERE agent_id = :agent_id AND name = :name"),
                    {"agent_id": agent_id, "name": name},
                )
                .mappings()
                .first()
            )
        return _decode(row)

    def list_for_agent(self, agent_id: str) -> List[Dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text("SELECT * FROM agent_schedules WHERE agent_id = :agent_id ORDER BY created_at"),
                    {"agent_id": agent_id},
                )
                .mappings()
                .all()
            )
        return [d for d in (_decode(r) for r in rows) if d is not None]

    def list_for_owner(self, owner_user_id: str) -> List[Dict[str, Any]]:
        """Every schedule belonging to this owner's LIVE agents, newest first.

        The read behind the activity view, which asks "what do I have
        scheduled" across a stack rather than one agent at a time. Joined
        rather than composed from ``list_for_agent`` per agent so the question
        costs one query instead of one per agent — and so the agent's name
        arrives with the row, since every caller needs it to say WHOSE
        schedule this is.

        `is_default` rides along with the name because a caller drawing the
        agent's MARK needs to know which register it wears — the default agent
        has no monogram anywhere else in the product, and deriving one would
        put a confident "DE" (for the word "Default") on screen.

        `agent_status` rides along for the same kind of reason: the sweep
        refuses to dispatch a schedule whose agent is still a draft
        (``_dispatch_if_due``), so a listing without it would show a confident
        "Next run in 2h" for a row that is not going to run.

        Soft-deleted agents are excluded. Their schedules are deleted with the
        agent (``delete_for_agent`` in the agent-delete cascade), so a row
        surviving here would be one the sweep already refuses to dispatch
        (``_dispatch_if_due`` returns early on ``deleted_at``) — listing it
        would promise a run that cannot happen.
        """
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT s.*, a.name AS agent_name, a.slug AS agent_slug, "
                        "a.is_default AS agent_is_default, a.status AS agent_status "
                        "FROM agent_schedules s "
                        "JOIN agents a ON a.id = s.agent_id "
                        "WHERE a.owner_user_id = :owner_user_id AND a.deleted_at IS NULL "
                        "ORDER BY s.created_at DESC"
                    ),
                    {"owner_user_id": owner_user_id},
                )
                .mappings()
                .all()
            )
        return [d for d in (_decode(r) for r in rows) if d is not None]

    def count_for_agent(self, agent_id: str) -> int:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text("SELECT COUNT(*) FROM agent_schedules WHERE agent_id = :agent_id"),
                {"agent_id": agent_id},
            ).scalar_one()
        return int(value)

    def list_enabled(self) -> List[Dict[str, Any]]:
        """See ``AgentSchedulesRepository.list_enabled``'s docstring."""
        with self._engine.connect() as conn:
            rows = (
                conn.execute(sa.text("SELECT * FROM agent_schedules WHERE enabled = TRUE ORDER BY created_at"))
                .mappings()
                .all()
            )
        return [d for d in (_decode(r) for r in rows) if d is not None]

    def update(self, id: str, *, reanchor_at: Optional[datetime] = None, **fields: Any) -> None:
        with self._engine.begin() as conn:
            update_on(conn, id, fields, reanchor_at=reanchor_at)

    def delete(self, id: str) -> None:
        with self._engine.begin() as conn:
            delete_on(conn, id)

    def delete_for_agent(self, agent_id: str) -> None:
        """See ``AgentSchedulesRepository.delete_for_agent``'s docstring."""
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM agent_schedules WHERE agent_id = :agent_id"), {"agent_id": agent_id})

    def set_home_session(self, id: str, session_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE agent_schedules SET home_session_id = :session_id WHERE id = :id"),
                {"session_id": session_id, "id": id},
            )

    def list_homed_in(self, agent_id: str, session_id: str) -> List[Dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM agent_schedules WHERE agent_id = :agent_id "
                        "AND home_session_id = :session_id ORDER BY name"
                    ),
                    {"agent_id": agent_id, "session_id": session_id},
                )
                .mappings()
                .all()
            )
        return [d for d in (_decode(r) for r in rows) if d is not None]

    def reanchor(self, id: str, now: datetime) -> None:
        """See ``AgentSchedulesRepository.reanchor``'s docstring."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE agent_schedules SET last_run_at = :now, updated_at = :now WHERE id = :id"),
                {"now": now, "id": id},
            )

    def claim_for_run(
        self,
        id: str,
        expected_last_run_at: Optional[datetime],
        now: datetime,
        expected_revision: Optional[int] = None,
    ) -> bool:
        """See ``AgentSchedulesRepository.claim_for_run``'s docstring — same
        NULL-safe ``IS NOT DISTINCT FROM`` comparison, standard SQL on both
        engines. A paused schedule, or one whose configuration changed since
        the sweep read it (``expected_revision``), is not claimed."""
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    """
                    UPDATE agent_schedules
                    SET last_run_at = :now, updated_at = :now
                    WHERE id = :id AND enabled = TRUE
                      AND last_run_at IS NOT DISTINCT FROM :expected
                      AND (CAST(:revision AS INTEGER) IS NULL OR config_revision = CAST(:revision AS INTEGER))
                    RETURNING id
                    """
                ),
                {"now": now, "id": id, "expected": expected_last_run_at, "revision": expected_revision},
            ).first()
        return row is not None

    def record_dispatch_result(self, id: str, status: str, job_id: Optional[str] = None) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE agent_schedules SET last_status = :status, last_job_id = :job_id, "
                    "updated_at = :updated_at WHERE id = :id"
                ),
                {"status": status, "job_id": job_id, "updated_at": datetime.now(UTC), "id": id},
            )
