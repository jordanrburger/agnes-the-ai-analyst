from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.agent_instruction_history import RevisionMeta, audit_revision, record_revision_on

_UNIQUE_NAME_TABLES = ("agent_schedules", "agent_triggers")
_PLAIN_TABLES = (
    "agent_runs",
    "agent_schedule_proposals",
    "agent_questions",
    "standing_instructions",
    "copilot_background_runs",
    "agent_artifacts",
    "monitoring_sets",
    "report_action_runs",
    "chat_channels",
    "agent_exchange_policies",
)
_KEYED_TABLES: dict[str, tuple[str, ...]] = {
    "agent_tool_approvals": ("grant_key",),
    "agent_contacts": ("user_id",),
    "user_agent_admin_tools": ("user_id",),
    "artifact_agent_content_grants": ("artifact_id",),
}
_ARTIFACT_AGENT_COLUMNS = ("chat_agent_id", "expiry_reminder_agent_id")
_OPEN_TASK_STATES = "('queued', 'running', 'waiting_for_answer')"
_MOVE_TASKS = (
    "UPDATE agent_tasks AS t SET agent_id = :into WHERE t.agent_id = :from AND ("
    f"t.state NOT IN {_OPEN_TASK_STATES} OR NOT EXISTS ("
    "SELECT 1 FROM agent_tasks o WHERE o.agent_id = :into "
    f"AND o.state IN {_OPEN_TASK_STATES} "
    "AND (o.subject_id = t.subject_id OR (o.state = 'running' AND t.state = 'running'))))"
)

_MOVE_CONVERSATIONS = (
    "UPDATE chat_sessions AS s SET agent_id = CAST(:into AS VARCHAR), agent_thread = CASE "
    "WHEN s.agent_thread = 'topic' AND EXISTS (SELECT 1 FROM agent_tasks t WHERE t.topic_session_id = s.id "
    "AND t.agent_id = CAST(:into AS VARCHAR) "
    f"AND t.state IN {_OPEN_TASK_STATES}) THEN s.agent_thread END WHERE s.user_email = :email AND s.agent_id = :from"
)

_MOVE_CHANNEL_SEATS = (
    "UPDATE chat_sessions AS s SET agent_id = CAST(:into AS VARCHAR) "
    "FROM chat_channel_threads AS t JOIN chat_channels AS c ON c.id = t.channel_id "
    "WHERE s.channel_thread_id = t.id AND s.channel_thread_id IS NOT NULL AND s.archived = FALSE "
    "AND c.agent_id = :into AND s.agent_id = :from"
)


_NAME_LIMIT = 200


def _free_name(name: str, taken: set[str]) -> str:
    index = 1
    while True:
        suffix = " (Chief of Staff)" if index == 1 else f" (Chief of Staff {index})"
        candidate = name[: _NAME_LIMIT - len(suffix)] + suffix
        if candidate not in taken:
            return candidate
        index += 1


def _rename_clashes(conn: Connection, table: str, moved: dict[str, str]) -> None:
    taken = {
        str(name)
        for (name,) in conn.execute(sa.text(f"SELECT name FROM {table} WHERE agent_id IN (:from, :into)"), moved)
    }
    clashes = conn.execute(
        sa.text(
            f"SELECT t.id, t.name FROM {table} AS t WHERE t.agent_id = :from AND EXISTS ("
            f"SELECT 1 FROM {table} o WHERE o.agent_id = :into AND o.name = t.name) ORDER BY t.name, t.id"
        ),
        moved,
    ).all()
    for row_id, name in clashes:
        renamed = _free_name(str(name), taken)
        taken.add(renamed)
        conn.execute(sa.text(f"UPDATE {table} SET name = :name WHERE id = :id"), {"name": renamed, "id": row_id})


_PIN_HOME = (
    "UPDATE chat_sessions SET pinned_at = COALESCE(pinned_at, CURRENT_TIMESTAMP) "
    "WHERE user_email = :email AND agent_id = :into AND agent_thread = 'main' AND NOT archived"
)


def _settle_home(conn: Connection, owner_email: str, moved: dict[str, str]) -> dict[str, int]:
    params = {**moved, "email": owner_email}
    incoming = conn.execute(
        sa.text(
            "SELECT id FROM chat_sessions WHERE user_email = :email AND agent_id = :from AND agent_thread = 'main' "
            "FOR UPDATE"
        ),
        params,
    ).scalar()
    counts = {"home_conversation": 0, "former_home_archived": 0, "former_home_kept": 0}
    if incoming is None:
        conn.execute(sa.text(_PIN_HOME), params)
        return counts
    counts["former_home_archived"] = conn.execute(
        sa.text(
            "UPDATE chat_sessions AS s SET agent_thread = NULL, pinned_at = NULL, archived = TRUE "
            "WHERE s.user_email = :email AND s.agent_id = :into AND s.agent_thread = 'main' "
            "AND s.message_count = 0 AND NOT EXISTS (SELECT 1 FROM chat_messages m WHERE m.session_id = s.id)"
        ),
        params,
    ).rowcount
    counts["former_home_kept"] = conn.execute(
        sa.text(
            "UPDATE chat_sessions SET agent_thread = NULL, pinned_at = NULL "
            "WHERE user_email = :email AND agent_id = :into AND agent_thread = 'main'"
        ),
        params,
    ).rowcount
    counts["home_conversation"] = conn.execute(
        sa.text(
            "UPDATE chat_sessions SET agent_id = :into, archived = FALSE, "
            "pinned_at = COALESCE(pinned_at, CURRENT_TIMESTAMP) WHERE id = :home"
        ),
        {**params, "home": incoming},
    ).rowcount
    return counts


def _move_in_flight(conn: Connection, owner_email: str, moved: dict[str, str]) -> dict[str, int]:
    return {
        "agent_tasks": conn.execute(sa.text(_MOVE_TASKS), moved).rowcount,
        "conversations": conn.execute(sa.text(_MOVE_CONVERSATIONS), {**moved, "email": owner_email}).rowcount,
        "agent_runs": conn.execute(
            sa.text("UPDATE agent_runs SET agent_id = :into WHERE agent_id = :from"), moved
        ).rowcount,
        "agent_tasks_cancelled": conn.execute(
            sa.text(
                "UPDATE agent_tasks SET state = 'cancelled', end_code = 'agent_merged', "
                "finished_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP "
                f"WHERE agent_id = :from AND state IN {_OPEN_TASK_STATES}"
            ),
            moved,
        ).rowcount,
    }


class PersonalAgentsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def lock_user(self, conn: Connection, user_id: str) -> None:
        conn.execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtext('personal_agents:' || CAST(:uid AS TEXT)))"),
            {"uid": user_id},
        )

    def get(self, user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return self.get_in(conn, user_id)

    def get_in(self, conn: Connection, user_id: str) -> dict[str, Any] | None:
        row = (
            conn.execute(sa.text("SELECT * FROM personal_agents WHERE user_id = :uid"), {"uid": user_id})
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def bound_agent_in(self, conn: Connection, agent_id: str) -> dict[str, Any] | None:
        row = conn.execute(sa.text("SELECT * FROM agents WHERE id = :id"), {"id": agent_id}).mappings().first()
        return dict(row) if row else None

    def get_by_agent(self, agent_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM personal_agents WHERE agent_id = :aid"), {"aid": agent_id})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def is_personal_agent(self, agent_id: str) -> bool:
        return self.get_by_agent(agent_id) is not None

    def personal_agent_ids(self, agent_ids: list[str]) -> set[str]:
        ids = sorted(set(agent_ids))
        if not ids:
            return set()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT agent_id FROM personal_agents WHERE agent_id = ANY(:ids)"), {"ids": ids}
            ).all()
        return {r[0] for r in rows}

    def insert(self, conn: Connection, user_id: str, agent_id: str) -> None:
        conn.execute(
            sa.text("INSERT INTO personal_agents (user_id, agent_id) VALUES (:uid, :aid) ON CONFLICT DO NOTHING"),
            {"uid": user_id, "aid": agent_id},
        )

    def rebind(self, conn: Connection, user_id: str, agent_id: str) -> None:
        conn.execute(
            sa.text(
                "UPDATE personal_agents SET agent_id = :aid, updated_at = CURRENT_TIMESTAMP, "
                "state = CASE WHEN paused_reason = 'agent_deleted' THEN 'active' ELSE state END, "
                "paused_reason = CASE WHEN paused_reason = 'agent_deleted' THEN NULL ELSE paused_reason END "
                "WHERE user_id = :uid"
            ),
            {"uid": user_id, "aid": agent_id},
        )

    def pin_home_on(self, conn: Connection, *, owner_email: str, agent_id: str) -> None:
        conn.execute(sa.text(_PIN_HOME), {"email": owner_email, "into": agent_id})

    def merged_into(self, agent_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM personal_agents WHERE merged_agent_id = :aid"), {"aid": agent_id})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def merge_agent_on(
        self, conn: Connection, *, user_id: str, owner_email: str, from_agent_id: str, into_agent: dict[str, Any]
    ) -> dict[str, int]:
        from src.repositories.agents_pg import soft_delete_on

        into = str(into_agent["id"])
        moved = {"from": from_agent_id, "into": into}
        counts: dict[str, int] = _settle_home(conn, owner_email, moved)
        counts["agent_tasks"] = conn.execute(sa.text(_MOVE_TASKS), moved).rowcount
        counts["conversations"] = (
            conn.execute(sa.text(_MOVE_CONVERSATIONS), {**moved, "email": owner_email}).rowcount
            + counts["home_conversation"]
        )
        home_id = conn.execute(
            sa.text(
                "SELECT id FROM chat_sessions WHERE user_email = :email AND agent_id = :into AND agent_thread = 'main' "
                "ORDER BY started_at, id LIMIT 1"
            ),
            {"email": owner_email, "into": into},
        ).scalar()
        for table in _UNIQUE_NAME_TABLES:
            _rename_clashes(conn, table, moved)
            home = (
                ", home_session_id = COALESCE(CAST(:home AS VARCHAR), home_session_id)"
                if table == "agent_schedules"
                else ""
            )
            counts[table] = conn.execute(
                sa.text(f"UPDATE {table} SET agent_id = :into{home} WHERE agent_id = :from"), {**moved, "home": home_id}
            ).rowcount
        for table in _PLAIN_TABLES:
            counts[table] = conn.execute(
                sa.text(f"UPDATE {table} SET agent_id = :into WHERE agent_id = :from"), moved
            ).rowcount
        counts["channel_seats"] = conn.execute(sa.text(_MOVE_CHANNEL_SEATS), moved).rowcount
        for table, keys in _KEYED_TABLES.items():
            same = " AND ".join(f"o.{key} = t.{key}" for key in keys)
            counts[table] = conn.execute(
                sa.text(
                    f"UPDATE {table} AS t SET agent_id = :into WHERE t.agent_id = :from "
                    f"AND NOT EXISTS (SELECT 1 FROM {table} o WHERE o.agent_id = :into AND {same})"
                ),
                moved,
            ).rowcount
        for column in _ARTIFACT_AGENT_COLUMNS:
            counts[f"artifacts_{column}"] = conn.execute(
                sa.text(f"UPDATE artifacts SET {column} = :into WHERE {column} = :from"), moved
            ).rowcount
        counts["agent_responsibilities"] = conn.execute(
            sa.text(
                "UPDATE agent_responsibilities SET agent_id = CAST(:into AS VARCHAR), position = position + "
                "(SELECT COALESCE(max(o.position), 0) FROM agent_responsibilities o "
                "WHERE o.agent_id = CAST(:into AS VARCHAR)) "
                "WHERE agent_id = :from"
            ),
            moved,
        ).rowcount
        counts["spending_mandates"] = conn.execute(
            sa.text(
                "UPDATE spending_mandates AS t SET agent_id = :into WHERE t.agent_id = :from "
                "AND NOT (t.session_id IS NULL AND t.status = 'active' AND EXISTS (SELECT 1 FROM spending_mandates o "
                "WHERE o.agent_id = :into AND o.funding_user_id = t.funding_user_id "
                "AND o.session_id IS NULL AND o.status = 'active'))"
            ),
            moved,
        ).rowcount
        counts["agent_priorities"] = conn.execute(
            sa.text(
                "UPDATE agent_priorities SET agent_id = :into, updated_at = CURRENT_TIMESTAMP "
                "WHERE agent_id = :from AND NOT EXISTS (SELECT 1 FROM agent_priorities o WHERE o.agent_id = :into)"
            ),
            moved,
        ).rowcount
        counts["tone"] = conn.execute(
            sa.text(
                "UPDATE agents AS kept SET tone = gone.tone, updated_at = CURRENT_TIMESTAMP FROM agents AS gone "
                "WHERE kept.id = :into AND gone.id = :from "
                "AND btrim(COALESCE(gone.tone, '')) NOT IN ('', 'concise') "
                "AND btrim(COALESCE(kept.tone, '')) IN ('', 'concise')"
            ),
            moved,
        ).rowcount
        counts["artifact_watch_channels"] = conn.execute(
            sa.text("UPDATE artifact_watch_channels SET agent_id = :into, agent_slug = :slug WHERE agent_id = :from"),
            {**moved, "slug": str(into_agent.get("slug") or "")},
        ).rowcount
        counts["agent_webhooks_disabled"] = conn.execute(
            sa.text(
                "UPDATE agent_webhooks SET active = FALSE, disabled_at = CURRENT_TIMESTAMP, "
                "updated_at = CURRENT_TIMESTAMP WHERE agent_id = :from AND active"
            ),
            moved,
        ).rowcount
        counts["agent_keys_revoked"] = conn.execute(
            sa.text(
                "UPDATE personal_access_tokens SET revoked_at = CURRENT_TIMESTAMP "
                "WHERE agent_id = :from AND revoked_at IS NULL"
            ),
            moved,
        ).rowcount
        conn.execute(
            sa.text(
                "UPDATE personal_agents SET agent_id = :into, merged_agent_id = :from, updated_at = CURRENT_TIMESTAMP, "
                "state = CASE WHEN paused_reason = 'agent_deleted' THEN 'active' ELSE state END, "
                "paused_reason = CASE WHEN paused_reason = 'agent_deleted' THEN NULL ELSE paused_reason END "
                "WHERE user_id = :uid"
            ),
            {**moved, "uid": user_id},
        )
        for key, value in _move_in_flight(conn, owner_email, moved).items():
            counts[key] = counts.get(key, 0) + value
        counts["retired"] = int(soft_delete_on(conn, from_agent_id))
        return {key: value for key, value in counts.items() if value}

    def set_merged_alias_on(self, conn: Connection, user_id: str, agent_id: str) -> None:
        conn.execute(
            sa.text("UPDATE personal_agents SET merged_agent_id = :aid WHERE user_id = :uid"),
            {"uid": user_id, "aid": agent_id},
        )

    def drop_on(self, conn: Connection, user_id: str) -> dict[str, Any] | None:
        row = (
            conn.execute(sa.text("DELETE FROM personal_agents WHERE user_id = :uid RETURNING *"), {"uid": user_id})
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def set_about(self, user_id: str, about: str) -> None:
        with self._engine.begin() as conn:
            self.set_about_on(conn, user_id, about)

    def set_about_on(self, conn: Connection, user_id: str, about: str) -> None:
        conn.execute(
            sa.text("UPDATE personal_agents SET about = :about, updated_at = CURRENT_TIMESTAMP WHERE user_id = :uid"),
            {"uid": user_id, "about": about or None},
        )

    def set_state(self, user_id: str, state: str, reason: str | None = None) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE personal_agents SET state = :state, paused_reason = :reason, "
                    "updated_at = CURRENT_TIMESTAMP WHERE user_id = :uid"
                ),
                {"state": state, "reason": reason if state == "paused" else None, "uid": user_id},
            )
            return self.get_in(conn, user_id)

    def claim_budget_notice(self, user_id: str, period: str) -> bool:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "UPDATE personal_agents SET budget_notice_period = :period "
                    "WHERE user_id = :uid AND budget_notice_period IS DISTINCT FROM :period RETURNING user_id"
                ),
                {"uid": user_id, "period": period},
            ).first()
        return row is not None

    def list_active_user_ids(self) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text("SELECT user_id FROM personal_agents WHERE state = 'active' ORDER BY user_id"))
            return [str(row[0]) for row in rows]

    def refresh_agent_prompts(self, prompt: str, previous: tuple[str, ...] = ()) -> int:
        revisions = []
        with self._engine.begin() as conn:
            stale = conn.execute(
                sa.text(
                    "SELECT id, system_prompt FROM agents "
                    "WHERE id IN (SELECT agent_id FROM personal_agents) AND NOT is_default "
                    "AND (system_prompt IS NULL OR btrim(system_prompt) = '' "
                    "OR system_prompt = ANY(CAST(:previous AS TEXT[]))) "
                    "ORDER BY id FOR UPDATE"
                ),
                {"previous": [text for text in previous if text != prompt]},
            ).all()
            for agent_id, old_prompt in stale:
                conn.execute(
                    sa.text("UPDATE agents SET system_prompt = :prompt, updated_at = CURRENT_TIMESTAMP WHERE id = :id"),
                    {"prompt": prompt, "id": agent_id},
                )
                revisions.append(record_revision_on(conn, agent_id, old_prompt, prompt, RevisionMeta(source="import")))
        for revision in revisions:
            audit_revision(revision)
        return len(stale)
