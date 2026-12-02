from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.repositories.agent_pauses_pg import is_paused_on, lock_agent_shared_on
from src.repositories.data_app_agent_access_pg import add_append_agent_on, append_agent_held_on
from src.repositories.agent_schedules_pg import ScheduleConflict, delete_on, insert_within_cap_on, update_on

_COLUMNS = (
    "id, agent_id, owner_user_id, session_id, name, schedule, timezone, prompt, status, schedule_id, "
    "action, target_schedule_id, expected_revision, before, applied_revision, applied_in_turn, undone_at, "
    "created_at, expires_at, decided_at, tool_names, tool_grants, granted_keys, tool_apps"
)
APP_GRANT_PREFIX = "app_append:"
RETRY_WINDOW = timedelta(minutes=2)
LENIENT_ACTIONS = frozenset({"pause", "delete"})
INVERSE_ACTION = {"create": "delete", "update": "update", "pause": "resume", "resume": "pause", "delete": "create"}
TERM_COLUMNS = ("name", "schedule", "timezone", "prompt")


class ProposalRefusal(Exception):
    def __init__(self, code: str, status: int = 409) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _decode(row: Any, now: datetime) -> dict[str, Any] | None:
    if row is None:
        return None
    out = dict(row)
    if out["status"] == "created":
        out["status"] = "applied"
    for column in ("before", "tool_names", "tool_grants", "granted_keys", "tool_apps"):
        if isinstance(out.get(column), str):
            out[column] = json.loads(out[column])
    if out["status"] == "pending" and out["expires_at"] <= now:
        out["status"] = "expired"
    return out


def agent_owned_on(conn: Any, agent_id: str, owner_user_id: str) -> bool:
    row = (
        conn.execute(sa.text("SELECT owner_user_id, deleted_at FROM agents WHERE id = :a"), {"a": agent_id})
        .mappings()
        .first()
    )
    return row is not None and row["deleted_at"] is None and str(row["owner_user_id"]) == str(owner_user_id)


def agent_block_reason_on(
    conn: Any, agent_id: str, owner_user_id: str, action: str = "create", default_allowed: bool = False
) -> str | None:
    row = (
        conn.execute(
            sa.text("SELECT owner_user_id, status, is_default, deleted_at FROM agents WHERE id = :a"),
            {"a": agent_id},
        )
        .mappings()
        .first()
    )
    if row is None or row["deleted_at"] is not None or str(row["owner_user_id"]) != str(owner_user_id):
        return "agent_not_found"
    if action in LENIENT_ACTIONS:
        return None
    if row["is_default"] and not default_allowed:
        return "default_agent"
    if (row["status"] or "") == "draft":
        return "agent_is_draft"
    if is_paused_on(conn, agent_id):
        return "agent_paused"
    return None


def _lock_proposals_on(conn: Any, agent_id: str, owner_user_id: str) -> None:
    conn.execute(
        sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
        {"k": f"agent-schedule-proposals:{agent_id}:{owner_user_id}"},
    )


def _supersede_on(
    conn: Any, agent_id: str, owner_user_id: str, target_schedule_id: str | None, name: str, now: datetime
) -> None:
    if target_schedule_id is not None:
        conn.execute(
            sa.text(
                "UPDATE agent_schedule_proposals SET status = 'superseded', decided_at = :now "
                "WHERE agent_id = :a AND owner_user_id = :o AND status = 'pending' "
                "AND target_schedule_id = :target"
            ),
            {"now": now, "a": agent_id, "o": owner_user_id, "target": target_schedule_id},
        )
        return
    conn.execute(
        sa.text(
            "UPDATE agent_schedule_proposals SET status = 'superseded', decided_at = :now "
            "WHERE agent_id = :a AND owner_user_id = :o AND status = 'pending' "
            "AND action = 'create' AND name = :name"
        ),
        {"now": now, "a": agent_id, "o": owner_user_id, "name": name},
    )


def _insert_on(conn: Any, fields: dict[str, Any], now: datetime) -> dict[str, Any]:
    conn.execute(
        sa.text(
            """
            INSERT INTO agent_schedule_proposals
              (id, agent_id, owner_user_id, session_id, name, schedule, timezone, prompt,
               status, action, target_schedule_id, expected_revision, before, tool_names, tool_grants, tool_apps,
               created_at, expires_at)
            VALUES
              (:id, :agent_id, :owner_user_id, :session_id, :name, :schedule, :timezone, :prompt,
               'pending', :action, :target, :revision, CAST(:before AS JSONB), CAST(:tool_names AS JSONB),
               CAST(:tool_grants AS JSONB), CAST(:tool_apps AS JSONB),
               :now, :expires_at)
            """
        ),
        {
            **fields,
            "before": json.dumps(fields["before"]) if fields["before"] is not None else None,
            "tool_names": json.dumps(fields["tool_names"]) if fields.get("tool_names") is not None else None,
            "tool_grants": json.dumps(fields["tool_grants"]) if fields.get("tool_grants") is not None else None,
            "tool_apps": json.dumps(fields["tool_apps"]) if fields.get("tool_apps") is not None else None,
            "now": now,
        },
    )
    row = (
        conn.execute(sa.text(f"SELECT {_COLUMNS} FROM agent_schedule_proposals WHERE id = :id"), {"id": fields["id"]})
        .mappings()
        .first()
    )
    decoded = _decode(row, now)
    assert decoded is not None
    return decoded


def _revision_on(conn: Any, schedule_id: str) -> int:
    return int(
        conn.execute(
            sa.text("SELECT config_revision FROM agent_schedules WHERE id = :id"), {"id": schedule_id}
        ).scalar_one()
    )


def _conflict_code(exc: ScheduleConflict) -> str:
    return "schedule_name_taken" if exc.code == "name_taken" else "schedule_changed"


def _app_id(key: str) -> str:
    return key[len(APP_GRANT_PREFIX) :]


def _deployed_app_on(conn: Any, app_id: str) -> bool:
    row = conn.execute(
        sa.text(
            "SELECT 1 FROM data_apps WHERE id = :id AND trashed_at IS NULL AND is_draft IS NOT TRUE "
            "AND repo_mode <> 'linked' AND COALESCE(deployed_sha, '') <> '' FOR SHARE"
        ),
        {"id": app_id},
    ).first()
    return row is not None


def _grant_tools_on(conn: Any, proposal: dict[str, Any], owner_user_id: str) -> list[str]:
    grants = proposal.get("tool_grants") or []
    if not grants:
        return []
    agent_id = proposal["agent_id"]
    conn.execute(sa.text("SELECT id FROM agents WHERE id = :a FOR SHARE"), {"a": agent_id})
    standing = {str(grant["key"]) for grant in grants if grant.get("standing")}
    standing_tools = sorted(key for key in standing if not key.startswith(APP_GRANT_PREFIX))
    if standing_tools:
        held = set(
            conn.execute(
                sa.text("SELECT grant_key FROM agent_tool_approvals WHERE agent_id = :a AND grant_key = ANY(:keys)"),
                {"a": agent_id, "keys": standing_tools},
            ).scalars()
        )
        if held != set(standing_tools):
            raise ProposalRefusal("schedule_tools_changed")
    new = {str(grant["key"]) for grant in grants if not grant.get("standing")}
    keys = sorted(key for key in new if not key.startswith(APP_GRANT_PREFIX))
    app_grants = {
        str(grant["key"]): bool(grant.get("standing"))
        for grant in grants
        if str(grant["key"]).startswith(APP_GRANT_PREFIX)
    }
    added: list[str] = []
    for key in sorted(app_grants, key=_app_id):
        app_id = _app_id(key)
        if app_grants[key]:
            if not append_agent_held_on(conn, app_id, agent_id):
                raise ProposalRefusal("schedule_tools_changed")
            continue
        if not _deployed_app_on(conn, app_id):
            raise ProposalRefusal("schedule_tools_changed")
        if add_append_agent_on(conn, app_id, agent_id, owner_user_id):
            added.append(key)
    if keys:
        inserted = conn.execute(
            sa.text(
                "INSERT INTO agent_tool_approvals (agent_id, grant_key, created_by) "
                "SELECT CAST(:a AS VARCHAR), k, CAST(:u AS VARCHAR) FROM unnest(CAST(:keys AS VARCHAR[])) AS k "
                "ON CONFLICT (agent_id, grant_key) DO NOTHING RETURNING grant_key"
            ),
            {"a": agent_id, "u": owner_user_id, "keys": keys},
        ).scalars()
        added.extend(str(key) for key in inserted)
    return sorted(added)


class AgentScheduleProposalsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def agent_block_reason(
        self, agent_id: str, owner_user_id: str, action: str = "create", default_allowed: bool = False
    ) -> str | None:
        with self._engine.connect() as conn:
            return agent_block_reason_on(conn, agent_id, owner_user_id, action, default_allowed)

    def create(
        self,
        *,
        id: str,
        agent_id: str,
        owner_user_id: str,
        session_id: str,
        name: str,
        schedule: str,
        timezone: str,
        prompt: str,
        expires_at: datetime,
        max_pending: int,
        action: str = "create",
        target_schedule_id: str | None = None,
        expected_revision: int | None = None,
        before: dict[str, Any] | None = None,
        tool_names: list[str] | None = None,
        tool_grants: list[dict[str, Any]] | None = None,
        tool_apps: list[str] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        now = datetime.now(UTC)
        fields = {
            "id": id,
            "agent_id": agent_id,
            "owner_user_id": owner_user_id,
            "session_id": session_id,
            "name": name,
            "schedule": schedule,
            "timezone": timezone,
            "prompt": prompt,
            "action": action,
            "target": target_schedule_id,
            "revision": expected_revision,
            "before": before,
            "tool_names": tool_names,
            "tool_grants": tool_grants,
            "tool_apps": tool_apps,
            "expires_at": expires_at,
        }
        with self._engine.begin() as conn:
            _lock_proposals_on(conn, agent_id, owner_user_id)
            same = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM agent_schedule_proposals "
                        "WHERE agent_id = :a AND owner_user_id = :o AND status = 'pending' AND expires_at > :now "
                        "AND created_at > :since AND action = :action "
                        "AND target_schedule_id IS NOT DISTINCT FROM :target "
                        "AND expected_revision IS NOT DISTINCT FROM :revision "
                        "AND name = :name AND schedule = :schedule AND timezone = :timezone AND prompt = :prompt "
                        "AND tool_names IS NOT DISTINCT FROM CAST(:tool_names AS JSONB) "
                        "AND tool_grants IS NOT DISTINCT FROM CAST(:tool_grants AS JSONB) "
                        "AND tool_apps IS NOT DISTINCT FROM CAST(:tool_apps AS JSONB) "
                        "ORDER BY created_at DESC LIMIT 1"
                    ),
                    {
                        "a": agent_id,
                        "o": owner_user_id,
                        "now": now,
                        "since": now - RETRY_WINDOW,
                        "action": action,
                        "target": target_schedule_id,
                        "revision": expected_revision,
                        "name": name,
                        "schedule": schedule,
                        "timezone": timezone,
                        "prompt": prompt,
                        "tool_names": json.dumps(tool_names) if tool_names is not None else None,
                        "tool_grants": json.dumps(tool_grants) if tool_grants is not None else None,
                        "tool_apps": json.dumps(tool_apps) if tool_apps is not None else None,
                    },
                )
                .mappings()
                .first()
            )
            if same is not None:
                decoded_same = _decode(same, now)
                assert decoded_same is not None
                return decoded_same, True
            _supersede_on(conn, agent_id, owner_user_id, target_schedule_id, name, now)
            pending = conn.execute(
                sa.text(
                    "SELECT COUNT(*) FROM agent_schedule_proposals "
                    "WHERE agent_id = :a AND owner_user_id = :o AND status = 'pending' AND expires_at > :now"
                ),
                {"a": agent_id, "o": owner_user_id, "now": now},
            ).scalar_one()
            if int(pending) >= max_pending:
                raise ProposalRefusal("too_many_pending_proposals", 429)
            return _insert_on(conn, fields, now), False

    def create_applied(
        self,
        *,
        id: str,
        agent_id: str,
        owner_user_id: str,
        session_id: str,
        name: str,
        schedule: str,
        timezone: str,
        prompt: str,
        expires_at: datetime,
        cap: int,
        schedule_id: str,
        default_allowed: bool = False,
        action: str = "create",
        target_schedule_id: str | None = None,
        expected_revision: int | None = None,
        before: dict[str, Any] | None = None,
        tool_names: list[str] | None = None,
        tool_grants: list[dict[str, Any]] | None = None,
        tool_apps: list[str] | None = None,
    ) -> dict[str, Any]:
        now = datetime.now(UTC)
        fields = {
            "id": id,
            "agent_id": agent_id,
            "owner_user_id": owner_user_id,
            "session_id": session_id,
            "name": name,
            "schedule": schedule,
            "timezone": timezone,
            "prompt": prompt,
            "action": action,
            "target": target_schedule_id,
            "revision": expected_revision,
            "before": before,
            "tool_names": tool_names,
            "tool_grants": tool_grants,
            "tool_apps": tool_apps,
            "expires_at": expires_at,
        }
        with self._engine.begin() as conn:
            _lock_proposals_on(conn, agent_id, owner_user_id)
            _supersede_on(conn, agent_id, owner_user_id, target_schedule_id, name, now)
            proposal = _insert_on(conn, fields, now)
            applied_id, revision = self._apply_on(conn, proposal, owner_user_id, cap, schedule_id, default_allowed, now)
            granted = _grant_tools_on(conn, proposal, owner_user_id)
            return self._stamp(conn, id, "applied", now, applied_id, revision, in_turn=True, granted=granted)

    def list_recent(self, agent_id: str, owner_user_id: str, limit: int = 10) -> list[dict[str, Any]]:
        now = datetime.now(UTC)
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM agent_schedule_proposals "
                        "WHERE agent_id = :a AND owner_user_id = :o ORDER BY created_at DESC LIMIT :n"
                    ),
                    {"a": agent_id, "o": owner_user_id, "n": limit},
                )
                .mappings()
                .all()
            )
        return [d for d in (_decode(r, now) for r in rows) if d is not None]

    def purge_for_user(self, user_id: str) -> int:
        if not user_id:
            return 0
        with self._engine.begin() as conn:
            return (
                conn.execute(
                    sa.text("DELETE FROM agent_schedule_proposals WHERE owner_user_id = :u"), {"u": user_id}
                ).rowcount
                or 0
            )

    def delete_for_agent(self, agent_id: str) -> int:
        with self._engine.begin() as conn:
            return (
                conn.execute(
                    sa.text("DELETE FROM agent_schedule_proposals WHERE agent_id = :a"), {"a": agent_id}
                ).rowcount
                or 0
            )

    def purge_for_sessions(self, session_ids: list[str]) -> int:
        if not session_ids:
            return 0
        with self._engine.begin() as conn:
            return (
                conn.execute(
                    sa.text("DELETE FROM agent_schedule_proposals WHERE session_id = ANY(:ids)"),
                    {"ids": list(session_ids)},
                ).rowcount
                or 0
            )

    def get(self, id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text(f"SELECT {_COLUMNS} FROM agent_schedule_proposals WHERE id = :id"), {"id": id})
                .mappings()
                .first()
            )
        return _decode(row, datetime.now(UTC))

    def _lock_owned(self, conn: Any, id: str, owner_user_id: str, now: datetime) -> dict[str, Any]:
        row = (
            conn.execute(
                sa.text(f"SELECT {_COLUMNS} FROM agent_schedule_proposals WHERE id = :id FOR UPDATE"), {"id": id}
            )
            .mappings()
            .first()
        )
        proposal = _decode(row, now)
        if proposal is None or str(proposal["owner_user_id"]) != str(owner_user_id):
            raise ProposalRefusal("proposal_not_found", 404)
        return proposal

    def _stamp(
        self,
        conn: Any,
        id: str,
        status: str,
        now: datetime,
        schedule_id: str | None = None,
        revision: int | None = None,
        in_turn: bool = False,
        granted: list[str] | None = None,
    ) -> dict[str, Any]:
        conn.execute(
            sa.text(
                "UPDATE agent_schedule_proposals SET status = :status, schedule_id = :schedule_id, decided_at = :now, "
                "applied_revision = :revision, applied_in_turn = :in_turn, "
                "granted_keys = COALESCE(CAST(:granted AS JSONB), granted_keys) "
                "WHERE id = :id"
            ),
            {
                "status": status,
                "schedule_id": schedule_id,
                "now": now,
                "id": id,
                "revision": revision,
                "in_turn": in_turn,
                "granted": json.dumps(granted) if granted is not None else None,
            },
        )
        row = (
            conn.execute(sa.text(f"SELECT {_COLUMNS} FROM agent_schedule_proposals WHERE id = :id"), {"id": id})
            .mappings()
            .first()
        )
        decoded = _decode(row, now)
        assert decoded is not None
        return decoded

    def decline(self, id: str, owner_user_id: str) -> dict[str, Any]:
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            proposal = self._lock_owned(conn, id, owner_user_id, now)
            if proposal["status"] in ("declined", "superseded"):
                return proposal
            if proposal["status"] in ("applied", "undone"):
                raise ProposalRefusal("proposal_already_applied")
            if proposal["status"] == "expired":
                raise ProposalRefusal("proposal_expired")
            return self._stamp(conn, id, "declined", now)

    def confirm(
        self,
        id: str,
        owner_user_id: str,
        cap: int,
        schedule_id: str,
        default_allowed: bool = False,
        tool_grants: list[dict[str, Any]] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            proposal = self._lock_owned(conn, id, owner_user_id, now)
            if proposal["status"] in ("applied", "undone"):
                if not agent_owned_on(conn, proposal["agent_id"], owner_user_id):
                    raise ProposalRefusal("agent_not_found", 404)
                return proposal, False
            if proposal["status"] == "declined":
                raise ProposalRefusal("proposal_declined")
            if proposal["status"] == "expired":
                raise ProposalRefusal("proposal_expired")
            if proposal["status"] == "superseded":
                raise ProposalRefusal("proposal_superseded")
            if tool_grants is not None:
                conn.execute(
                    sa.text("UPDATE agent_schedule_proposals SET tool_grants = CAST(:g AS JSONB) WHERE id = :id"),
                    {"g": json.dumps(tool_grants), "id": id},
                )
                proposal = {**proposal, "tool_grants": tool_grants}
            applied_id, revision = self._apply_on(conn, proposal, owner_user_id, cap, schedule_id, default_allowed, now)
            granted = _grant_tools_on(conn, proposal, owner_user_id)
            return self._stamp(conn, id, "applied", now, applied_id, revision, granted=granted), True

    def undo(
        self, id: str, owner_user_id: str, cap: int, schedule_id: str, default_allowed: bool = False
    ) -> tuple[dict[str, Any], bool]:
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            proposal = self._lock_owned(conn, id, owner_user_id, now)
            if proposal["status"] == "undone":
                if not agent_owned_on(conn, proposal["agent_id"], owner_user_id):
                    raise ProposalRefusal("agent_not_found", 404)
                return proposal, False
            if proposal["status"] != "applied" or proposal.get("applied_revision") is None:
                raise ProposalRefusal("proposal_not_undoable")
            lock_agent_shared_on(conn, proposal["agent_id"])
            inverse = INVERSE_ACTION[proposal["action"]]
            blocked = agent_block_reason_on(conn, proposal["agent_id"], owner_user_id, inverse, default_allowed)
            if blocked is not None:
                raise ProposalRefusal(blocked, 404 if blocked == "agent_not_found" else 409)
            try:
                restored = self._invert_on(conn, proposal, cap, schedule_id, now)
            except ScheduleConflict as exc:
                raise ProposalRefusal(_conflict_code(exc), 409) from exc
            conn.execute(
                sa.text(
                    "UPDATE agent_schedule_proposals SET status = 'undone', undone_at = :now, schedule_id = :sid "
                    "WHERE id = :id"
                ),
                {"now": now, "sid": restored, "id": id},
            )
            row = (
                conn.execute(sa.text(f"SELECT {_COLUMNS} FROM agent_schedule_proposals WHERE id = :id"), {"id": id})
                .mappings()
                .first()
            )
            decoded = _decode(row, now)
            assert decoded is not None
            return decoded, True

    def _invert_on(self, conn: Any, proposal: dict[str, Any], cap: int, schedule_id: str, now: datetime) -> str | None:
        action = proposal["action"]
        target = proposal["schedule_id"]
        revision = proposal["applied_revision"]
        before = proposal.get("before") or {}
        zone = before["stored_timezone"] if "stored_timezone" in before else before.get("timezone")
        if action == "create":
            delete_on(conn, target, revision)
            return str(target)
        if action == "pause":
            update_on(conn, target, {"enabled": True}, reanchor_at=now, expected_revision=revision)
        elif action == "resume":
            update_on(conn, target, {"enabled": False}, expected_revision=revision)
        elif action == "update":
            update_on(
                conn,
                target,
                {**{column: before[column] for column in TERM_COLUMNS}, "timezone": zone},
                reanchor_on_cadence_change=True,
                expected_revision=revision,
            )
        if action != "delete":
            if "home_session_id" in before:
                conn.execute(
                    sa.text("UPDATE agent_schedules SET home_session_id = :home WHERE id = :id"),
                    {"home": before["home_session_id"], "id": target},
                )
            return str(target)
        outcome = insert_within_cap_on(
            conn,
            cap,
            id=schedule_id,
            agent_id=proposal["agent_id"],
            name=before["name"],
            schedule=before["schedule"],
            prompt=before["prompt"],
            enabled=bool(before.get("enabled", True)),
            response_format=before.get("response_format"),
            timezone=zone,
            home_session_id=before.get("home_session_id"),
        )
        if outcome == "limit":
            raise ProposalRefusal("schedule_limit", 400)
        if outcome == "name_taken":
            raise ScheduleConflict("name_taken")
        return schedule_id

    def _apply_on(
        self,
        conn: Any,
        proposal: dict[str, Any],
        owner_user_id: str,
        cap: int,
        schedule_id: str,
        default_allowed: bool,
        now: datetime,
    ) -> tuple[str, int]:
        action = proposal["action"]
        lock_agent_shared_on(conn, proposal["agent_id"])
        blocked = agent_block_reason_on(conn, proposal["agent_id"], owner_user_id, action, default_allowed)
        if blocked is not None:
            raise ProposalRefusal(blocked, 404 if blocked == "agent_not_found" else 409)
        if action == "create":
            outcome = insert_within_cap_on(
                conn,
                cap,
                id=schedule_id,
                agent_id=proposal["agent_id"],
                name=proposal["name"],
                schedule=proposal["schedule"],
                prompt=proposal["prompt"],
                timezone=proposal["timezone"],
            )
            if outcome == "limit":
                raise ProposalRefusal("schedule_limit", 400)
            if outcome == "name_taken":
                raise ProposalRefusal("schedule_name_taken", 409)
            return schedule_id, _revision_on(conn, schedule_id)
        target = proposal["target_schedule_id"]
        expected = proposal["expected_revision"]
        try:
            self._apply_to_target(conn, proposal, target, expected, now)
        except ScheduleConflict as exc:
            raise ProposalRefusal(_conflict_code(exc), 409) from exc
        if action == "delete":
            return str(target), int(expected)
        return str(target), _revision_on(conn, str(target))

    def _apply_to_target(
        self, conn: Any, proposal: dict[str, Any], target: str | None, expected: int | None, now: datetime
    ) -> None:
        if target is None or expected is None:
            raise ScheduleConflict("schedule_changed")
        owner = conn.execute(sa.text("SELECT agent_id FROM agent_schedules WHERE id = :id"), {"id": target}).first()
        if owner is None or owner[0] != proposal["agent_id"]:
            raise ScheduleConflict("schedule_changed")
        action = proposal["action"]
        self._keep_for_undo_on(conn, proposal["id"], target)
        if action == "delete":
            delete_on(conn, target, expected)
        elif action == "pause":
            update_on(conn, target, {"enabled": False}, expected_revision=expected)
        elif action == "resume":
            update_on(conn, target, {"enabled": True}, reanchor_at=now, expected_revision=expected)
        else:
            update_on(
                conn,
                target,
                {
                    "name": proposal["name"],
                    "schedule": proposal["schedule"],
                    "timezone": proposal["timezone"],
                    "prompt": proposal["prompt"],
                },
                reanchor_on_cadence_change=True,
                expected_revision=expected,
            )

    def _keep_for_undo_on(self, conn: Any, proposal_id: str, target: str) -> None:
        held = (
            conn.execute(
                sa.text("SELECT response_format, home_session_id, timezone FROM agent_schedules WHERE id = :id"),
                {"id": target},
            )
            .mappings()
            .first()
        )
        if held is None:
            return
        fmt = held["response_format"]
        extra = {
            "response_format": json.loads(fmt) if isinstance(fmt, str) else fmt,
            "home_session_id": held["home_session_id"],
            "stored_timezone": held["timezone"],
        }
        conn.execute(
            sa.text(
                "UPDATE agent_schedule_proposals SET before = COALESCE(before, '{}'::jsonb) || CAST(:extra AS JSONB) "
                "WHERE id = :id"
            ),
            {"extra": json.dumps(extra), "id": proposal_id},
        )
