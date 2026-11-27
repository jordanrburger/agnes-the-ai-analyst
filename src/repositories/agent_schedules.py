"""Repository for scheduled agent runs (v119, agent schedules).

Design doc: docs/superpowers/specs/2026-08-17-agent-schedules-design.md.
A schedule is a run-type label (``name``, unique per agent) + a cadence
string in the product's shared schedule grammar (``src.scheduler.
is_valid_schedule``) + the prompt sent to the agent on each fire.

``claim_for_run`` is the atomic dispatch primitive: the run-due sweep
(``POST /api/v1/agents/run-due``) reads a row, decides due-ness with
``src.scheduler.is_table_due``, then calls this with the ``last_run_at`` it
just read — the UPDATE only lands if that value is unchanged, so a second,
concurrent sweep tick can't double-fire the same row (optimistic
concurrency, no row lock needed).

NOTE (A3 PG-first ratchet): ``response_format`` is a Postgres-only column
(``migrations/versions/0164_sched_response_format.py`` — this
DuckDB ladder is frozen at v124 and does not gain it). ``create()``/
``update()`` take the parameter because a shared API handler
(``app/api/agent_schedules.py``) calls both repos identically, but a
NON-NULL value raises the typed ``RequiresPostgresBackend`` (the app-wide
handler answers ``501``) rather than being accepted and dropped: a schedule
that silently lost its requested schema would run unvalidated while still
looking configured. An absent or explicit-``None`` value is a no-op (nothing
to store, nothing to clear), and every read reports ``response_format:
None``, which is the truth on this backend. See
``src/repositories/agent_schedules_pg.py`` for the PG-only pair and
``CLAUDE.md`` -> "Dual-backend discipline".
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Dict, List, Optional

import duckdb

from src.repository_errors import RequiresPostgresBackend

_UPDATABLE = frozenset({"name", "schedule", "prompt", "enabled"})


class AgentSchedulesRepository:
    def __init__(self, conn: duckdb.DuckDBPyConnection):
        self.conn = conn

    def _row_to_dict(self, row) -> Optional[Dict[str, Any]]:
        if not row:
            return None
        columns = [desc[0] for desc in self.conn.description]
        d = dict(zip(columns, row))
        d["response_format"] = None  # see module docstring's A3 note
        d["timezone"] = None
        return d

    def _rows_to_dicts(self, rows) -> List[Dict[str, Any]]:
        if not rows:
            return []
        columns = [desc[0] for desc in self.conn.description]
        out = [dict(zip(columns, r)) for r in rows]
        for d in out:
            d["response_format"] = None  # see module docstring's A3 note
            d["timezone"] = None
        return out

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
        # `response_format` has no column on this backend (module docstring's A3
        # note): refuse BEFORE the INSERT, so nothing is created that would run
        # without the schema the caller asked for.
        if response_format is not None:
            raise RequiresPostgresBackend("agent_schedules.response_format")
        if timezone is not None:
            raise RequiresPostgresBackend("agent_schedules.timezone")
        # last_run_at is stamped at creation so the cadence anchors here: a
        # brand-new row is NOT immediately due (is_table_due treats "never
        # run" as always-due, and an unattended agent run spends tokens — the
        # catch-up-on-create surprise a data sync tolerates is wrong for
        # agents; Devin Review on #1404). First fire = next cadence tick.
        now = datetime.now(UTC)
        self.conn.execute(
            """INSERT INTO agent_schedules
            (id, agent_id, name, schedule, prompt, enabled, last_run_at, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [id, agent_id, name, schedule, prompt, enabled, now, now, now],
        )

    def create_within_cap(self, cap: int, **fields: Any) -> str:
        if self.count_for_agent(fields["agent_id"]) >= cap:
            return "limit"
        if self.get_by_name(fields["agent_id"], fields["name"]) is not None:
            return "name_taken"
        self.create(**fields)
        return "created"

    def get(self, id: str) -> Optional[Dict[str, Any]]:
        row = self.conn.execute("SELECT * FROM agent_schedules WHERE id = ?", [id]).fetchone()
        return self._row_to_dict(row)

    def get_by_name(self, agent_id: str, name: str) -> Optional[Dict[str, Any]]:
        row = self.conn.execute(
            "SELECT * FROM agent_schedules WHERE agent_id = ? AND name = ?",
            [agent_id, name],
        ).fetchone()
        return self._row_to_dict(row)

    def list_for_agent(self, agent_id: str) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM agent_schedules WHERE agent_id = ? ORDER BY created_at",
            [agent_id],
        ).fetchall()
        return self._rows_to_dicts(rows)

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
        rows = self.conn.execute(
            "SELECT s.*, a.name AS agent_name, a.slug AS agent_slug, "
            "a.is_default AS agent_is_default, a.status AS agent_status "
            "FROM agent_schedules s "
            "JOIN agents a ON a.id = s.agent_id "
            "WHERE a.owner_user_id = ? AND a.deleted_at IS NULL "
            "ORDER BY s.created_at DESC",
            [owner_user_id],
        ).fetchall()
        return self._rows_to_dicts(rows)

    def count_for_agent(self, agent_id: str) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) FROM agent_schedules WHERE agent_id = ?",
            [agent_id],
        ).fetchone()
        return int(row[0]) if row else 0

    def list_enabled(self) -> List[Dict[str, Any]]:
        """Every enabled row, across all agents/owners — the run-due sweep's
        walk set. Due-ness/agent-liveness is decided by the caller, one row
        at a time, so a single bad row never aborts the sweep."""
        rows = self.conn.execute(
            "SELECT * FROM agent_schedules WHERE enabled = TRUE ORDER BY created_at",
        ).fetchall()
        return self._rows_to_dicts(rows)

    def update(self, id: str, *, reanchor_at: Optional[datetime] = None, **fields: Any) -> None:
        # `response_format` is a real, whitelisted field on the PG sibling
        # but has no column here (see the module docstring's A3 note). A
        # non-null value is refused up front — before any other field is
        # applied, so a refused PATCH changes nothing — and an explicit null
        # (a "clear") is the no-op it is on a backend that never stores one.
        if fields.get("response_format") is not None:
            raise RequiresPostgresBackend("agent_schedules.response_format")
        fields.pop("response_format", None)
        if fields.get("timezone") is not None:
            raise RequiresPostgresBackend("agent_schedules.timezone")
        fields.pop("timezone", None)
        bad = set(fields) - _UPDATABLE
        if bad:
            raise ValueError(f"cannot update non-whitelisted field(s): {sorted(bad)}")
        if not fields:
            return
        set_clauses = [f"{col} = ?" for col in fields]
        params: List[Any] = list(fields.values())
        # `reanchor_at`: move the cadence anchor in the SAME statement as a
        # cadence edit (see `reanchor`). Two statements left a window where a
        # sweep read the new cadence against the old anchor and fired a
        # catch-up run.
        if reanchor_at is not None:
            set_clauses.append("last_run_at = ?")
            params.append(reanchor_at)
        set_clauses.append("updated_at = ?")
        params.append(datetime.now(UTC))
        params.append(id)
        self.conn.execute(
            f"UPDATE agent_schedules SET {', '.join(set_clauses)} WHERE id = ?",
            params,
        )

    def delete(self, id: str) -> None:
        self.conn.execute("DELETE FROM agent_schedules WHERE id = ?", [id])

    def delete_for_agent(self, agent_id: str) -> None:
        """Cascade leg of agent delete — schedules die with the agent."""
        self.conn.execute("DELETE FROM agent_schedules WHERE agent_id = ?", [agent_id])

    def set_home_session(self, id: str, session_id: str) -> None:
        raise RequiresPostgresBackend("agent_schedules.home_session_id")

    def list_homed_in(self, agent_id: str, session_id: str) -> List[Dict[str, Any]]:
        return []

    def reanchor(self, id: str, now: datetime) -> None:
        """Move the cadence anchor to ``now`` without recording a run.

        Called when a schedule's CADENCE changes. ``is_table_due`` measures
        from ``last_run_at``, so without this an edit can make the very next
        sweep tick fire a run nobody asked for: "every 1h" edited to
        "daily 07:00" at 08:00, with the last run at 06:00, reads as a missed
        07:00 slot and catches up at once. Re-anchoring applies the rule a
        NEW schedule already follows (its first run is the next cadence tick,
        never an immediate one). ``last_status`` / ``last_job_id`` are left
        alone: they describe the last real dispatch, which still happened.
        """
        self.conn.execute(
            "UPDATE agent_schedules SET last_run_at = ?, updated_at = ? WHERE id = ?",
            [now, now, id],
        )

    def claim_for_run(
        self,
        id: str,
        expected_last_run_at: Optional[datetime],
        now: datetime,
        expected_revision: Optional[int] = None,
    ) -> bool:
        """Atomically set ``last_run_at = now`` iff it still equals
        ``expected_last_run_at`` (the value the caller read just before
        deciding due-ness).

        Returns True iff this caller won the claim. ``IS NOT DISTINCT FROM``
        is NULL-safe (a never-run row reads ``last_run_at IS NULL``), and is
        standard SQL supported identically on the Postgres sibling. A paused
        row is not claimed; ``expected_revision`` is honoured on Postgres only
        (this backend has no configuration revision).
        """
        result = self.conn.execute(
            """UPDATE agent_schedules
               SET last_run_at = ?, updated_at = ?
               WHERE id = ? AND enabled = TRUE AND last_run_at IS NOT DISTINCT FROM ?
               RETURNING id""",
            [now, now, id, expected_last_run_at],
        ).fetchone()
        return result is not None

    def record_dispatch_result(self, id: str, status: str, job_id: Optional[str] = None) -> None:
        """Record the outcome of one dispatch attempt (``'enqueued'`` or
        ``'failed_enqueue'``) — terminal job outcomes live on the job row +
        webhooks, not here."""
        self.conn.execute(
            "UPDATE agent_schedules SET last_status = ?, last_job_id = ?, updated_at = ? WHERE id = ?",
            [status, job_id, datetime.now(UTC), id],
        )
