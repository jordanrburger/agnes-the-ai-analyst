from __future__ import annotations

import json
import secrets
from collections.abc import Callable, Iterable
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.agents_managed import assert_unmanaged
from src.chat_channels.context_cache import invalidates_context
from src.brain_testing.context import stamp_value

CHANNEL_SEAT_EMAIL_PREFIX = "channel:"
ROLE_OWNER = "owner"
ROLE_MANAGER = "manager"
ROLE_MEMBER = "member"
ROLES = (ROLE_OWNER, ROLE_MANAGER, ROLE_MEMBER)
STATUS_RUNNING = "running"
STATUS_DONE = "done"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"
STATUS_REFUSED = "refused"
AUTHOR_PERSON = "person"
AUTHOR_AGENT = "agent"
AUTHOR_SYSTEM = "system"
POLICY_OPEN = "open"
POLICY_ROW = "restricted:row_policy"
POLICY_DOCUMENT = "restricted:document_access"
POLICY_MISSING = "restricted:missing"
LEASE_EXPIRED = "lease_expired"


def seat_email(channel_id: str) -> str:
    return f"{CHANNEL_SEAT_EMAIL_PREFIX}{channel_id}"


def is_seat_email(value: str | None) -> bool:
    return isinstance(value, str) and value.startswith(CHANNEL_SEAT_EMAIL_PREFIX)


class ChannelNotFound(LookupError):
    pass


class ThreadNotFound(LookupError):
    pass


class TurnNotFound(LookupError):
    pass


class MemberNotFound(LookupError):
    pass


class MemberLimitReached(Exception):
    def __init__(self, limit: int) -> None:
        super().__init__(f"member limit reached: {limit}")
        self.limit = limit


class ThreadLimitReached(Exception):
    def __init__(self, limit: int) -> None:
        super().__init__(f"open thread limit reached: {limit}")
        self.limit = limit


class LastOwner(Exception):
    pass


class ThreadClosed(Exception):
    pass


class ChannelArchived(Exception):
    pass


class ThreadBusy(Exception):
    def __init__(self, turn: dict) -> None:
        super().__init__("a turn is running in this thread")
        self.turn = turn


class TurnRunning(Exception):
    pass


class AdmissionRefused(Exception):
    def __init__(self, code: str, detail: dict | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail or {}


class ActorCapReached(Exception):
    def __init__(self, active: int, cap: int) -> None:
        super().__init__("actor_concurrency_cap")
        self.active = active
        self.cap = cap


class TurnFenced(Exception):
    pass


class ReadBeyondThread(Exception):
    def __init__(self, last_seq: int) -> None:
        super().__init__(f"read position beyond the thread's last message: {last_seq}")
        self.last_seq = last_seq


def _new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


def _row(mapping: Any) -> dict:
    return dict(mapping) if mapping is not None else {}


class ChatChannelsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @staticmethod
    def _lock_channel(conn: Connection, channel_id: str) -> dict:
        row = (
            conn.execute(sa.text("SELECT * FROM chat_channels WHERE id = :id FOR UPDATE"), {"id": channel_id})
            .mappings()
            .first()
        )
        if row is None:
            raise ChannelNotFound(channel_id)
        return dict(row)

    @staticmethod
    def _lock_thread(conn: Connection, thread_id: str) -> dict:
        row = (
            conn.execute(sa.text("SELECT * FROM chat_channel_threads WHERE id = :id FOR UPDATE"), {"id": thread_id})
            .mappings()
            .first()
        )
        if row is None:
            raise ThreadNotFound(thread_id)
        return dict(row)

    @classmethod
    def _lock_pair(cls, conn: Connection, thread_id: str) -> tuple[dict, dict]:
        owner = conn.execute(
            sa.text("SELECT channel_id FROM chat_channel_threads WHERE id = :id"), {"id": thread_id}
        ).first()
        if owner is None:
            raise ThreadNotFound(thread_id)
        channel = cls._lock_channel(conn, owner[0])
        thread = cls._lock_thread(conn, thread_id)
        return thread, channel

    @classmethod
    def _cancel_in_tx(
        cls, conn: Connection, channel_id: str, code: str, *, actor_user_id: str | None = None
    ) -> list[dict]:
        sql = (
            "UPDATE chat_channel_turns SET status = 'cancelled', refusal_code = :code, ended_at = now() "
            "WHERE channel_id = :c AND status = 'running'"
        )
        params: dict[str, Any] = {"code": code, "c": channel_id}
        if actor_user_id is not None:
            sql += " AND actor_user_id = :a"
            params["a"] = actor_user_id
        rows = [dict(r) for r in conn.execute(sa.text(sql + " RETURNING *"), params).mappings().all()]
        for row in rows:
            thread = cls._lock_thread(conn, row["thread_id"])
            cls._insert_message(
                conn,
                thread,
                author_kind=AUTHOR_SYSTEM,
                author_user_id=None,
                body=f"turn_cancelled:{code}",
                turn_id=row["id"],
            )
        return rows

    @staticmethod
    def _members(conn: Connection, channel_id: str) -> list[dict]:
        rows = (
            conn.execute(
                sa.text(
                    "SELECT * FROM chat_channel_members WHERE channel_id = :c AND left_at IS NULL ORDER BY joined_at, user_id"
                ),
                {"c": channel_id},
            )
            .mappings()
            .all()
        )
        return [dict(r) for r in rows]

    def create_channel(
        self,
        *,
        name: str,
        description: str,
        agent_id: str,
        created_by_user_id: str,
        scope_items: Iterable[dict],
        context_mode: str = "floor",
        kind: str | None = None,
        source_conversation_id: str | None = None,
        artifact_id: str | None = None,
    ) -> dict:
        channel_id = _new_id("ch")
        extra = {
            "context_mode": context_mode if context_mode != "floor" else None,
            "kind": kind,
            "source_conversation_id": source_conversation_id,
            "artifact_id": artifact_id,
        }
        columns = "".join(f", {key}" for key, value in extra.items() if value is not None)
        values = "".join(f", :{key}" for key, value in extra.items() if value is not None)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    f"INSERT INTO chat_channels (id, name, description, agent_id, created_by_user_id{columns}) "
                    f"VALUES (:id, :name, :description, :agent_id, :creator{values})"
                ),
                {
                    "id": channel_id,
                    "name": name,
                    "description": description,
                    "agent_id": agent_id,
                    "creator": created_by_user_id,
                    **{key: value for key, value in extra.items() if value is not None},
                },
            )
            conn.execute(
                sa.text(
                    "INSERT INTO chat_channel_members (channel_id, user_id, role, added_by_user_id) "
                    "VALUES (:c, :u, 'owner', :u)"
                ),
                {"c": channel_id, "u": created_by_user_id},
            )
            for item in scope_items:
                conn.execute(
                    sa.text(
                        "INSERT INTO chat_channel_scope_items "
                        "(channel_id, resource_type, resource_id, declared_resource_type, declared_resource_id, "
                        "policy_state) VALUES (:c, :rt, :rid, :drt, :drid, :state) ON CONFLICT DO NOTHING"
                    ),
                    {
                        "c": channel_id,
                        "rt": item["resource_type"],
                        "rid": item["resource_id"],
                        "drt": item["declared_resource_type"],
                        "drid": item["declared_resource_id"],
                        "state": item["policy_state"],
                    },
                )
        channel = self.get_channel(channel_id)
        assert channel is not None
        return channel

    def set_artifact(self, channel_id: str, artifact_id: str) -> bool:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text("UPDATE chat_channels SET artifact_id = :a WHERE id = :c AND artifact_id IS NULL RETURNING id"),
                {"a": artifact_id, "c": channel_id},
            ).first()
        return row is not None

    def set_main_thread(self, channel_id: str, thread_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE chat_channels SET main_thread_id = :t WHERE id = :c"), {"t": thread_id, "c": channel_id}
            )

    def get_channel(self, channel_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM chat_channels WHERE id = :id"), {"id": channel_id})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def list_channels_for_user(self, user_id: str, *, include_archived: bool = False) -> list[dict]:
        sql = (
            "SELECT c.* FROM chat_channels c JOIN chat_channel_members m ON m.channel_id = c.id "
            "WHERE m.user_id = :u AND m.left_at IS NULL"
        )
        if not include_archived:
            sql += " AND c.archived_at IS NULL"
        sql += " ORDER BY c.created_at DESC, c.id"
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), {"u": user_id}).mappings().all()
        return [dict(r) for r in rows]

    def list_all_channels(self, *, include_archived: bool = True, limit: int = 200) -> list[dict]:
        sql = "SELECT * FROM chat_channels"
        if not include_archived:
            sql += " WHERE archived_at IS NULL"
        sql += " ORDER BY created_at DESC, id LIMIT :limit"
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), {"limit": limit}).mappings().all()
        return [dict(r) for r in rows]

    def list_channels_for_agent(self, agent_id: str) -> list[dict]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text("SELECT * FROM chat_channels WHERE agent_id = :a AND archived_at IS NULL ORDER BY id"),
                    {"a": agent_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def update_channel(self, channel_id: str, *, name: str | None = None, description: str | None = None) -> dict:
        with self._engine.begin() as conn:
            if self._lock_channel(conn, channel_id)["archived_at"] is not None:
                raise ChannelArchived(channel_id)
            conn.execute(
                sa.text(
                    "UPDATE chat_channels SET name = COALESCE(:name, name), "
                    "description = COALESCE(:description, description), updated_at = now() WHERE id = :id"
                ),
                {"id": channel_id, "name": name, "description": description},
            )
        channel = self.get_channel(channel_id)
        assert channel is not None
        return channel

    @invalidates_context
    def archive_channel(self, channel_id: str) -> tuple[dict, list[dict]]:
        with self._engine.begin() as conn:
            self._lock_channel(conn, channel_id)
            conn.execute(
                sa.text(
                    "UPDATE chat_channels SET archived_at = COALESCE(archived_at, now()), updated_at = now() "
                    "WHERE id = :id"
                ),
                {"id": channel_id},
            )
            cancelled = self._cancel_in_tx(conn, channel_id, "channel_archived")
        channel = self.get_channel(channel_id)
        assert channel is not None
        return channel, cancelled

    @invalidates_context
    def delete_channel(self, channel_id: str) -> list[str]:
        with self._engine.begin() as conn:
            self._lock_channel(conn, channel_id)
            seat_ids = [
                r[0]
                for r in conn.execute(
                    sa.text(
                        "SELECT s.id FROM chat_sessions s JOIN chat_channel_threads t ON t.id = s.channel_thread_id "
                        "WHERE t.channel_id = :c"
                    ),
                    {"c": channel_id},
                ).all()
            ]
            if seat_ids:
                conn.execute(sa.text("DELETE FROM chat_broker_tickets WHERE session_id = ANY(:ids)"), {"ids": seat_ids})
                conn.execute(
                    sa.text("DELETE FROM chat_message_feedback WHERE session_id = ANY(:ids)"), {"ids": seat_ids}
                )
                conn.execute(
                    sa.text(
                        "UPDATE llm_calls SET session_id = NULL, turn_id = NULL, user_id = NULL "
                        "WHERE session_id = ANY(:ids)"
                    ),
                    {"ids": seat_ids},
                )
                conn.execute(sa.text("DELETE FROM chat_sessions WHERE id = ANY(:ids)"), {"ids": seat_ids})
            conn.execute(sa.text("DELETE FROM chat_channels WHERE id = :id"), {"id": channel_id})
        return seat_ids

    @invalidates_context
    def set_state(
        self, channel_id: str, *, sealed_reason: str | None, agent_gap: str | None
    ) -> tuple[dict, list[dict]]:
        cancelled: list[dict] = []
        with self._engine.begin() as conn:
            current = self._lock_channel(conn, channel_id)
            sealed_changed = (current["sealed_reason"] or None) != (sealed_reason or None)
            gap_changed = (current["agent_gap"] or None) != (agent_gap or None)
            if sealed_changed or gap_changed:
                conn.execute(
                    sa.text(
                        "UPDATE chat_channels SET sealed_reason = :sealed, agent_gap = :gap, "
                        "context_epoch = context_epoch + 1, updated_at = now() WHERE id = :id"
                    ),
                    {"id": channel_id, "sealed": sealed_reason, "gap": agent_gap},
                )
                if sealed_changed and sealed_reason is not None:
                    cancelled = self._cancel_in_tx(conn, channel_id, "channel_sealed")
        channel = self.get_channel(channel_id)
        assert channel is not None
        return channel, cancelled

    @invalidates_context
    def bump_epoch(self, channel_id: str) -> int:
        with self._engine.begin() as conn:
            self._lock_channel(conn, channel_id)
            row = conn.execute(
                sa.text(
                    "UPDATE chat_channels SET context_epoch = context_epoch + 1, updated_at = now() "
                    "WHERE id = :id RETURNING context_epoch"
                ),
                {"id": channel_id},
            ).first()
        assert row is not None
        return int(row[0])

    def list_members(self, channel_id: str, *, include_left: bool = False) -> list[dict]:
        sql = "SELECT * FROM chat_channel_members WHERE channel_id = :c"
        if not include_left:
            sql += " AND left_at IS NULL"
        sql += " ORDER BY joined_at, user_id"
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), {"c": channel_id}).mappings().all()
        return [dict(r) for r in rows]

    def active_member_ids(self, channel_id: str) -> list[str]:
        return [m["user_id"] for m in self.list_members(channel_id)]

    def get_member(self, channel_id: str, user_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM chat_channel_members WHERE channel_id = :c AND user_id = :u AND left_at IS NULL"
                    ),
                    {"c": channel_id, "u": user_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    @invalidates_context
    def add_member(
        self,
        channel_id: str,
        user_id: str,
        *,
        role: str,
        added_by_user_id: str | None,
        max_members: int,
        added_via_group_id: str | None = None,
    ) -> dict:
        with self._engine.begin() as conn:
            channel = self._lock_channel(conn, channel_id)
            if channel["archived_at"] is not None:
                raise ChannelArchived(channel_id)
            members = self._members(conn, channel_id)
            if all(m["user_id"] != user_id for m in members) and len(members) >= max_members:
                raise MemberLimitReached(max_members)
            baseline = {
                r[0]: int(r[1])
                for r in conn.execute(
                    sa.text("SELECT id, message_seq FROM chat_channel_threads WHERE channel_id = :c"),
                    {"c": channel_id},
                ).all()
            }
            conn.execute(
                sa.text(
                    "INSERT INTO chat_channel_members "
                    "(channel_id, user_id, role, added_by_user_id, added_via_group_id, joined_seq_by_thread) "
                    "VALUES (:c, :u, :role, :by, :via, CAST(:baseline AS jsonb)) "
                    "ON CONFLICT (channel_id, user_id) DO UPDATE SET "
                    "joined_seq_by_thread = CASE WHEN chat_channel_members.left_at IS NULL THEN "
                    "chat_channel_members.joined_seq_by_thread ELSE EXCLUDED.joined_seq_by_thread END, "
                    "role = CASE WHEN chat_channel_members.left_at IS NULL THEN chat_channel_members.role "
                    "ELSE EXCLUDED.role END, "
                    "added_by_user_id = CASE WHEN chat_channel_members.left_at IS NULL THEN "
                    "chat_channel_members.added_by_user_id ELSE EXCLUDED.added_by_user_id END, "
                    "added_via_group_id = CASE WHEN chat_channel_members.left_at IS NULL THEN "
                    "chat_channel_members.added_via_group_id ELSE EXCLUDED.added_via_group_id END, "
                    "joined_at = CASE WHEN chat_channel_members.left_at IS NULL THEN chat_channel_members.joined_at "
                    "ELSE now() END, left_at = NULL"
                ),
                {
                    "c": channel_id,
                    "u": user_id,
                    "role": role,
                    "by": added_by_user_id,
                    "via": added_via_group_id,
                    "baseline": json.dumps(baseline),
                },
            )
        member = self.get_member(channel_id, user_id)
        assert member is not None
        return member

    @invalidates_context
    def set_member_role(self, channel_id: str, user_id: str, role: str) -> dict:
        with self._engine.begin() as conn:
            self._lock_channel(conn, channel_id)
            members = self._members(conn, channel_id)
            target = next((m for m in members if m["user_id"] == user_id), None)
            if target is None:
                raise MemberNotFound(user_id)
            owners = [m for m in members if m["role"] == ROLE_OWNER]
            if target["role"] == ROLE_OWNER and role != ROLE_OWNER and len(owners) <= 1:
                raise LastOwner(user_id)
            conn.execute(
                sa.text("UPDATE chat_channel_members SET role = :role WHERE channel_id = :c AND user_id = :u"),
                {"role": role, "c": channel_id, "u": user_id},
            )
        member = self.get_member(channel_id, user_id)
        assert member is not None
        return member

    @invalidates_context
    def remove_member(self, channel_id: str, user_id: str) -> list[dict]:
        with self._engine.begin() as conn:
            self._lock_channel(conn, channel_id)
            members = self._members(conn, channel_id)
            target = next((m for m in members if m["user_id"] == user_id), None)
            if target is None:
                raise MemberNotFound(user_id)
            owners = [m for m in members if m["role"] == ROLE_OWNER]
            if target["role"] == ROLE_OWNER and len(owners) <= 1:
                raise LastOwner(user_id)
            conn.execute(
                sa.text(
                    "UPDATE chat_channel_members SET left_at = now() "
                    "WHERE channel_id = :c AND user_id = :u AND left_at IS NULL"
                ),
                {"c": channel_id, "u": user_id},
            )
            cancelled = self._cancel_in_tx(conn, channel_id, "member_removed", actor_user_id=user_id)
        return cancelled

    def list_scope_items(self, channel_id: str) -> list[dict]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM chat_channel_scope_items WHERE channel_id = :c "
                        "ORDER BY resource_type, resource_id"
                    ),
                    {"c": channel_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def list_scope_items_for_channels(self, channel_ids: Iterable[str]) -> dict[str, list[dict]]:
        ids = list(dict.fromkeys(channel_ids))
        out: dict[str, list[dict]] = {cid: [] for cid in ids}
        if not ids:
            return out
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM chat_channel_scope_items WHERE channel_id = ANY(:ids) "
                        "ORDER BY channel_id, resource_type, resource_id"
                    ),
                    {"ids": ids},
                )
                .mappings()
                .all()
            )
        for row in rows:
            out[row["channel_id"]].append(dict(row))
        return out

    def item_policy_states(self, items: Iterable[tuple[str, str]]) -> dict[tuple[str, str], str]:
        wanted = list(dict.fromkeys(items))
        tables = [rid for rt, rid in wanted if rt == "table"]
        collections = [rid for rt, rid in wanted if rt == "collection"]
        states: dict[tuple[str, str], str] = {}
        with self._engine.connect() as conn:
            if tables:
                rows = conn.execute(
                    sa.text("SELECT id, access_policy_sql FROM table_registry WHERE id = ANY(:ids)"),
                    {"ids": tables},
                ).all()
                seen = {r[0]: r[1] for r in rows}
                for rid in tables:
                    if rid not in seen:
                        states[("table", rid)] = POLICY_MISSING
                    elif seen[rid] is not None and str(seen[rid]).strip():
                        states[("table", rid)] = POLICY_ROW
                    else:
                        states[("table", rid)] = POLICY_OPEN
            if collections:
                existing = {
                    r[0]
                    for r in conn.execute(
                        sa.text("SELECT id FROM file_corpora WHERE id = ANY(:ids) AND NOT starts_with(id, 'anchor_')"),
                        {"ids": collections},
                    ).all()
                }
                from src.repositories import sp_origin_repo

                restricted = {row["id"] for row in sp_origin_repo().sharepoint_collections(collections)}
                for rid in collections:
                    if rid not in existing:
                        states[("collection", rid)] = POLICY_MISSING
                    elif rid in restricted:
                        states[("collection", rid)] = POLICY_DOCUMENT
                    else:
                        states[("collection", rid)] = POLICY_OPEN
        return states

    def agent_allows_channels(self, agent_id: str) -> bool:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT allow_in_channels FROM agents WHERE id = :id AND deleted_at IS NULL"),
                {"id": agent_id},
            ).first()
        return bool(row[0]) if row else False

    def set_agent_allows_channels(self, agent_id: str, allowed: bool) -> bool:
        assert_unmanaged(agent_id)
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("UPDATE agents SET allow_in_channels = :a, updated_at = now() WHERE id = :id"),
                {"a": bool(allowed), "id": agent_id},
            )
        return bool(result.rowcount)

    def create_thread(
        self,
        channel_id: str,
        *,
        title: str,
        started_by_user_id: str,
        max_open: int,
        member_session_user_id: str | None = None,
    ) -> dict:
        thread_id = _new_id("th")
        member_column, member_value = (", member_session_user_id", ", :member") if member_session_user_id else ("", "")
        with self._engine.begin() as conn:
            channel = self._lock_channel(conn, channel_id)
            if channel["archived_at"] is not None:
                raise ChannelArchived(channel_id)
            open_count = conn.execute(
                sa.text("SELECT COUNT(*) FROM chat_channel_threads WHERE channel_id = :c AND closed_at IS NULL"),
                {"c": channel_id},
            ).scalar()
            if int(open_count or 0) >= max_open:
                raise ThreadLimitReached(max_open)
            conn.execute(
                sa.text(
                    "INSERT INTO chat_channel_threads (id, channel_id, title, started_by_user_id, seat_epoch"
                    f"{member_column}) VALUES (:id, :c, :title, :u, :epoch{member_value})"
                ),
                {
                    "id": thread_id,
                    "c": channel_id,
                    "title": title,
                    "u": started_by_user_id,
                    "epoch": channel["context_epoch"],
                    "member": member_session_user_id,
                },
            )
        thread = self.get_thread(thread_id)
        assert thread is not None
        return thread

    def get_thread(self, thread_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM chat_channel_threads WHERE id = :id"), {"id": thread_id})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def list_threads(self, channel_id: str, *, include_closed: bool = False) -> list[dict]:
        sql = "SELECT * FROM chat_channel_threads WHERE channel_id = :c"
        if not include_closed:
            sql += " AND closed_at IS NULL"
        sql += " ORDER BY COALESCE(last_message_at, created_at) DESC, id"
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), {"c": channel_id}).mappings().all()
        return [dict(r) for r in rows]

    def update_thread(
        self,
        thread_id: str,
        *,
        actor_user_id: str,
        title: str | None = None,
        closed: bool | None = None,
        max_open: int,
    ) -> dict:
        with self._engine.begin() as conn:
            thread, channel = self._lock_pair(conn, thread_id)
            if channel["archived_at"] is not None:
                raise ChannelArchived(channel["id"])
            if closed is True and thread["closed_at"] is None:
                running = conn.execute(
                    sa.text(
                        "SELECT 1 FROM chat_channel_turns WHERE thread_id = :t AND status = 'running' "
                        "AND lease_expires_at > now()"
                    ),
                    {"t": thread_id},
                ).first()
                if running:
                    raise TurnRunning(thread_id)
            if closed is False and thread["closed_at"] is not None:
                open_count = conn.execute(
                    sa.text("SELECT COUNT(*) FROM chat_channel_threads WHERE channel_id = :c AND closed_at IS NULL"),
                    {"c": thread["channel_id"]},
                ).scalar()
                if int(open_count or 0) >= max_open:
                    raise ThreadLimitReached(max_open)
            conn.execute(
                sa.text(
                    "UPDATE chat_channel_threads SET title = COALESCE(:title, title), "
                    "closed_at = CASE WHEN CAST(:closed AS boolean) IS NULL THEN closed_at "
                    "WHEN CAST(:closed AS boolean) THEN COALESCE(closed_at, now()) ELSE NULL END, "
                    "closed_by_user_id = CASE WHEN CAST(:closed AS boolean) IS NULL THEN closed_by_user_id "
                    "WHEN CAST(:closed AS boolean) THEN COALESCE(closed_by_user_id, :actor) ELSE NULL END "
                    "WHERE id = :id"
                ),
                {"title": title, "closed": closed, "actor": actor_user_id, "id": thread_id},
            )
        updated = self.get_thread(thread_id)
        assert updated is not None
        return updated

    @staticmethod
    def _insert_message(
        conn: Connection,
        thread: dict,
        *,
        author_kind: str,
        author_user_id: str | None,
        body: str,
        mentions_agent: bool = False,
        turn_id: str | None = None,
        shared_from_private: bool = False,
        mentioned_user_ids: list[str] | None = None,
        agent_id: str | None = None,
        imported_from_conversation_id: str | None = None,
        from_thread_id: str | None = None,
        on_behalf_of_user_id: str | None = None,
        reply_to_message_id: str | None = None,
    ) -> dict:
        seq = int(thread["message_seq"]) + 1
        message_id = _new_id("msg")
        agent_column, agent_value = (", agent_id", ", :agent") if agent_id else ("", "")
        if imported_from_conversation_id:
            agent_column += ", imported_from_conversation_id"
            agent_value += ", :imported"
        if from_thread_id:
            agent_column += ", from_thread_id"
            agent_value += ", :from_thread"
        if on_behalf_of_user_id:
            agent_column += ", on_behalf_of_user_id"
            agent_value += ", :on_behalf_of"
        if reply_to_message_id:
            agent_column += ", reply_to_message_id"
            agent_value += ", :reply_to"
        row = (
            conn.execute(
                sa.text(
                    "INSERT INTO chat_channel_messages (id, channel_id, thread_id, seq, author_kind, author_user_id, "
                    f"turn_id, body, mentions_agent, shared_from_private, mentioned_user_ids{agent_column}) "
                    "VALUES (:id, :c, :t, :seq, :kind, :author, :turn, :body, :mentions, :shared, "
                    f"CAST(:mentioned AS jsonb){agent_value}) RETURNING *"
                ),
                {
                    "agent": agent_id,
                    "imported": imported_from_conversation_id,
                    "from_thread": from_thread_id,
                    "on_behalf_of": on_behalf_of_user_id,
                    "reply_to": reply_to_message_id,
                    "id": message_id,
                    "c": thread["channel_id"],
                    "t": thread["id"],
                    "seq": seq,
                    "kind": author_kind,
                    "author": author_user_id,
                    "turn": turn_id,
                    "body": body,
                    "mentions": bool(mentions_agent),
                    "shared": bool(shared_from_private),
                    "mentioned": json.dumps(list(mentioned_user_ids or [])),
                },
            )
            .mappings()
            .one()
        )
        conn.execute(
            sa.text("UPDATE chat_channel_threads SET message_seq = :seq, last_message_at = now() WHERE id = :t"),
            {"seq": seq, "t": thread["id"]},
        )
        thread["message_seq"] = seq
        return dict(row)

    def post_message(
        self,
        thread_id: str,
        *,
        author_user_id: str,
        body: str,
        mentions_agent: bool,
        resolve_mentions: Callable[[dict, list[dict]], list[str]] | None = None,
        precheck: Callable[[dict, dict, list[dict]], None] | None = None,
    ) -> dict:
        with self._engine.begin() as conn:
            thread, channel = self._lock_pair(conn, thread_id)
            if channel["archived_at"] is not None:
                raise ChannelArchived(channel["id"])
            if thread["closed_at"] is not None:
                raise ThreadClosed(thread_id)
            members = self._members(conn, channel["id"])
            if precheck is not None:
                precheck(channel, thread, members)
            message = self._insert_message(
                conn,
                thread,
                author_kind=AUTHOR_PERSON,
                author_user_id=author_user_id,
                body=body,
                mentions_agent=mentions_agent,
                mentioned_user_ids=resolve_mentions(channel, members) if resolve_mentions is not None else [],
            )
            self._advance_mark(conn, thread_id, author_user_id, int(message["seq"]))
            return message

    def import_messages(self, thread_id: str, rows: list[dict], *, conversation_id: str) -> int:
        with self._engine.begin() as conn:
            thread, _channel = self._lock_pair(conn, thread_id)
            for row in rows:
                self._insert_message(
                    conn,
                    thread,
                    author_kind=row["author_kind"],
                    author_user_id=row.get("author_user_id"),
                    body=row["body"],
                    agent_id=row.get("agent_id"),
                    imported_from_conversation_id=conversation_id,
                )
        return len(rows)

    def post_system_message(self, thread_id: str, *, body: str) -> dict:
        with self._engine.begin() as conn:
            thread, _channel = self._lock_pair(conn, thread_id)
            return self._insert_message(conn, thread, author_kind=AUTHOR_SYSTEM, author_user_id=None, body=body)

    def post_agent_message(self, thread_id: str, *, agent_id: str, body: str) -> dict:
        with self._engine.begin() as conn:
            thread, channel = self._lock_pair(conn, thread_id)
            if channel["archived_at"] is not None:
                raise ChannelArchived(channel["id"])
            if thread["closed_at"] is not None:
                raise ThreadClosed(thread_id)
            return self._insert_message(
                conn, thread, author_kind=AUTHOR_AGENT, author_user_id=None, body=body, agent_id=agent_id
            )

    def post_cross_session_message(
        self,
        thread_id: str,
        *,
        agent_id: str,
        body: str,
        from_thread_id: str,
        on_behalf_of_user_id: str | None,
        reply_to_message_id: str | None = None,
    ) -> dict:
        with self._engine.begin() as conn:
            thread, channel = self._lock_pair(conn, thread_id)
            if channel["archived_at"] is not None:
                raise ChannelArchived(channel["id"])
            if thread["closed_at"] is not None:
                raise ThreadClosed(thread_id)
            return self._insert_message(
                conn,
                thread,
                author_kind=AUTHOR_AGENT,
                author_user_id=None,
                body=body,
                agent_id=agent_id,
                from_thread_id=from_thread_id,
                on_behalf_of_user_id=on_behalf_of_user_id,
                reply_to_message_id=reply_to_message_id,
            )

    @staticmethod
    def _advance_mark(conn: Connection, thread_id: str, user_id: str, seq: int) -> None:
        conn.execute(
            sa.text(
                "INSERT INTO chat_channel_read_marks (thread_id, user_id, last_read_seq) VALUES (:t, :u, :seq) "
                "ON CONFLICT (thread_id, user_id) DO UPDATE SET "
                "last_read_seq = GREATEST(chat_channel_read_marks.last_read_seq, EXCLUDED.last_read_seq), "
                "updated_at = now()"
            ),
            {"t": thread_id, "u": user_id, "seq": int(seq)},
        )

    def mark_read(self, thread_id: str, user_id: str, seq: int) -> int:
        try:
            with self._engine.begin() as conn:
                thread = (
                    conn.execute(
                        sa.text("SELECT channel_id, message_seq FROM chat_channel_threads WHERE id = :t"),
                        {"t": thread_id},
                    )
                    .mappings()
                    .first()
                )
                if thread is None:
                    raise ThreadNotFound(thread_id)
                member = (
                    conn.execute(
                        sa.text(
                            "SELECT joined_seq_by_thread FROM chat_channel_members "
                            "WHERE channel_id = :c AND user_id = :u AND left_at IS NULL"
                        ),
                        {"c": thread["channel_id"], "u": user_id},
                    )
                    .mappings()
                    .first()
                )
                if member is None:
                    raise MemberNotFound(user_id)
                last_seq = int(thread["message_seq"])
                if int(seq) > last_seq:
                    raise ReadBeyondThread(last_seq)
                self._advance_mark(conn, thread_id, user_id, int(seq))
                mark = conn.execute(
                    sa.text("SELECT last_read_seq FROM chat_channel_read_marks WHERE thread_id = :t AND user_id = :u"),
                    {"t": thread_id, "u": user_id},
                ).scalar()
        except sa.exc.IntegrityError as exc:
            raise ThreadNotFound(thread_id) from exc
        baseline = int((member["joined_seq_by_thread"] or {}).get(thread_id, 0))
        return max(baseline, int(mark or 0))

    def read_state(
        self,
        user_id: str,
        *,
        channel_ids: list[str] | None = None,
        thread_ids: list[str] | None = None,
    ) -> list[dict]:
        if not channel_ids and not thread_ids:
            return []
        clauses = []
        params: dict[str, Any] = {"u": user_id}
        if channel_ids:
            clauses.append("t.channel_id = ANY(:channels)")
            params["channels"] = list(channel_ids)
        if thread_ids:
            clauses.append("t.id = ANY(:threads)")
            params["threads"] = list(thread_ids)
        sql = (
            "SELECT t.id AS thread_id, t.channel_id, t.message_seq, (t.closed_at IS NOT NULL) AS closed, "
            "GREATEST(COALESCE((m.joined_seq_by_thread ->> t.id)::bigint, 0), COALESCE(r.last_read_seq, 0)) "
            "AS read_seq "
            "FROM chat_channel_threads t "
            "JOIN chat_channel_members m ON m.channel_id = t.channel_id AND m.user_id = :u AND m.left_at IS NULL "
            "LEFT JOIN chat_channel_read_marks r ON r.thread_id = t.id AND r.user_id = :u "
            "WHERE (" + " OR ".join(clauses) + ") "
            "AND (t.member_session_user_id IS NULL OR t.member_session_user_id = :u)"
        )
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), params).mappings().all()
        return [
            {
                "thread_id": r["thread_id"],
                "channel_id": r["channel_id"],
                "closed": bool(r["closed"]),
                "last_seq": int(r["message_seq"]),
                "read_seq": int(r["read_seq"]),
                "unread": max(int(r["message_seq"]) - int(r["read_seq"]), 0),
            }
            for r in rows
        ]

    def unread_mention_counts(self, user_id: str, channel_ids: list[str]) -> dict[str, int]:
        if not channel_ids:
            return {}
        sql = (
            "SELECT t.channel_id AS channel_id, COUNT(*) AS n "
            "FROM chat_channel_messages msg "
            "JOIN chat_channel_threads t ON t.id = msg.thread_id AND t.closed_at IS NULL "
            "JOIN chat_channel_members m ON m.channel_id = t.channel_id AND m.user_id = :u AND m.left_at IS NULL "
            "LEFT JOIN chat_channel_read_marks r ON r.thread_id = t.id AND r.user_id = :u "
            "WHERE t.channel_id = ANY(:channels) "
            "AND (t.member_session_user_id IS NULL OR t.member_session_user_id = :u) "
            "AND msg.mentioned_user_ids @> CAST(:me AS jsonb) "
            "AND msg.seq > GREATEST(COALESCE((m.joined_seq_by_thread ->> t.id)::bigint, 0), "
            "COALESCE(r.last_read_seq, 0)) "
            "GROUP BY t.channel_id"
        )
        with self._engine.connect() as conn:
            rows = (
                conn.execute(sa.text(sql), {"u": user_id, "channels": list(channel_ids), "me": json.dumps([user_id])})
                .mappings()
                .all()
            )
        return {r["channel_id"]: int(r["n"]) for r in rows}

    def thread_state(self, thread_id: str, user_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT t.channel_id, t.message_seq, (t.closed_at IS NOT NULL) AS closed, "
                        "GREATEST(COALESCE((m.joined_seq_by_thread ->> t.id)::bigint, 0), "
                        "COALESCE(r.last_read_seq, 0)) AS read_seq, "
                        "u.id AS turn_id, u.kind AS turn_kind, u.status AS turn_status, "
                        "u.actor_user_id AS turn_actor_user_id "
                        "FROM chat_channel_threads t "
                        "JOIN chat_channel_members m ON m.channel_id = t.channel_id "
                        "AND m.user_id = :u AND m.left_at IS NULL "
                        "LEFT JOIN chat_channel_read_marks r ON r.thread_id = t.id AND r.user_id = :u "
                        "LEFT JOIN LATERAL (SELECT id, kind, status, actor_user_id FROM chat_channel_turns "
                        "WHERE thread_id = t.id AND status = 'running' LIMIT 1) u ON TRUE "
                        "WHERE t.id = :t AND (t.member_session_user_id IS NULL OR t.member_session_user_id = :u)"
                    ),
                    {"t": thread_id, "u": user_id},
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        last_seq = int(row["message_seq"])
        return {
            "channel_id": row["channel_id"],
            "last_seq": last_seq,
            "read_seq": min(int(row["read_seq"]), last_seq),
            "thread_closed": bool(row["closed"]),
            "turn": (
                {
                    "id": row["turn_id"],
                    "kind": row["turn_kind"],
                    "status": row["turn_status"],
                    "actor_user_id": row["turn_actor_user_id"],
                }
                if row["turn_id"] is not None
                else None
            ),
        }

    def list_channels_for_agent_member(self, agent_id: str, user_id: str) -> list[dict]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT c.* FROM chat_channels c JOIN chat_channel_members m ON m.channel_id = c.id "
                        "WHERE c.agent_id = :a AND c.archived_at IS NULL AND m.user_id = :u AND m.left_at IS NULL "
                        "ORDER BY c.created_at DESC, c.id"
                    ),
                    {"a": agent_id, "u": user_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def list_messages(self, thread_id: str, *, after_seq: int = 0, limit: int = 100) -> list[dict]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM chat_channel_messages WHERE thread_id = :t AND seq > :after "
                        "ORDER BY seq LIMIT :limit"
                    ),
                    {"t": thread_id, "after": after_seq, "limit": limit},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def list_messages_window(self, thread_id: str, *, after_seq: int, upto_seq: int, limit: int) -> list[dict]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM (SELECT * FROM chat_channel_messages WHERE thread_id = :t "
                        "AND seq > :after AND seq <= :upto ORDER BY seq DESC LIMIT :limit) newest ORDER BY seq"
                    ),
                    {"t": thread_id, "after": after_seq, "upto": upto_seq, "limit": limit},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def get_message(self, message_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM chat_channel_messages WHERE id = :id"), {"id": message_id})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def get_turn(self, turn_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM chat_channel_turns WHERE id = :id"), {"id": turn_id})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def running_turn_for_thread(self, thread_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM chat_channel_turns WHERE thread_id = :t AND status = 'running'"),
                    {"t": thread_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def running_turns_for_threads(self, thread_ids: Iterable[str]) -> dict[str, dict]:
        ids = list(dict.fromkeys(thread_ids))
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text("SELECT * FROM chat_channel_turns WHERE thread_id = ANY(:ids) AND status = 'running'"),
                    {"ids": ids},
                )
                .mappings()
                .all()
            )
        return {row["thread_id"]: dict(row) for row in rows}

    def running_turn_for_session(self, session_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT t.* FROM chat_channel_turns t JOIN chat_sessions s ON s.channel_thread_id = t.thread_id "
                        "WHERE s.id = :s AND s.archived = FALSE AND t.status = 'running'"
                    ),
                    {"s": session_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def running_turns(
        self, *, channel_id: str | None = None, actor_user_id: str | None = None, alive_only: bool = False
    ) -> list[dict]:
        clauses = ["status = 'running'"]
        if alive_only:
            clauses.append("lease_expires_at > now()")
        params: dict[str, Any] = {}
        if channel_id is not None:
            clauses.append("channel_id = :c")
            params["c"] = channel_id
        if actor_user_id is not None:
            clauses.append("actor_user_id = :a")
            params["a"] = actor_user_id
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text("SELECT * FROM chat_channel_turns WHERE " + " AND ".join(clauses) + " ORDER BY created_at"),
                    params,
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def count_running_for_actor(self, actor_user_id: str) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text(
                        "SELECT COUNT(*) FROM chat_channel_turns WHERE actor_user_id = :a AND status = 'running' "
                        "AND lease_expires_at > now()"
                    ),
                    {"a": actor_user_id},
                ).scalar()
                or 0
            )

    def expire_stale_turns(self) -> list[dict]:
        with self._engine.connect() as conn:
            candidates = [
                (r[0], r[1])
                for r in conn.execute(
                    sa.text(
                        "SELECT id, thread_id FROM chat_channel_turns "
                        "WHERE status = 'running' AND lease_expires_at <= now()"
                    )
                ).all()
            ]
        expired: list[dict] = []
        for turn_id, thread_id in candidates:
            with self._engine.begin() as conn:
                thread, _channel = self._lock_pair(conn, thread_id)
                expired.extend(self._expire_in_tx(conn, thread, turn_id=turn_id))
        return expired

    @classmethod
    def _expire_in_tx(cls, conn: Connection, thread: dict, *, turn_id: str | None = None) -> list[dict]:
        sql = (
            "UPDATE chat_channel_turns SET status = 'failed', refusal_code = :code, ended_at = now() "
            "WHERE thread_id = :t AND status = 'running' AND lease_expires_at <= now()"
        )
        params: dict[str, Any] = {"code": LEASE_EXPIRED, "t": thread["id"]}
        if turn_id is not None:
            sql += " AND id = :id"
            params["id"] = turn_id
        rows = [dict(r) for r in conn.execute(sa.text(sql + " RETURNING *"), params).mappings().all()]
        for row in rows:
            cls._insert_message(
                conn,
                thread,
                author_kind=AUTHOR_SYSTEM,
                author_user_id=None,
                body=f"turn_failed:{LEASE_EXPIRED}",
                turn_id=row["id"],
            )
        return rows

    def admit_turn(
        self,
        thread_id: str,
        *,
        actor_user_id: str,
        message_id: str | None,
        kind: str,
        lease_seconds: int,
        validate: Callable[[dict, dict, list[dict]], tuple[str, dict] | None],
        actor_cap: tuple[int, int] | None = None,
    ) -> dict:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
                {"key": f"chat_channel_actor:{actor_user_id}"},
            )
            thread, channel = self._lock_pair(conn, thread_id)
            self._expire_in_tx(conn, thread)
            running = (
                conn.execute(
                    sa.text("SELECT * FROM chat_channel_turns WHERE thread_id = :t AND status = 'running'"),
                    {"t": thread_id},
                )
                .mappings()
                .first()
            )
            if running is not None:
                raise ThreadBusy(dict(running))
            members = self._members(conn, channel["id"])
            refusal = validate(channel, thread, members)
            if refusal is not None:
                raise AdmissionRefused(refusal[0], refusal[1])
            if actor_cap is not None:
                cap, other_active = actor_cap
                running = int(
                    conn.execute(
                        sa.text(
                            "SELECT COUNT(*) FROM chat_channel_turns WHERE actor_user_id = :a "
                            "AND status = 'running' AND lease_expires_at > now()"
                        ),
                        {"a": actor_user_id},
                    ).scalar()
                    or 0
                )
                if other_active + running >= cap:
                    raise ActorCapReached(other_active + running, cap)
            turn_id = _new_id("turn")
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO chat_channel_turns (id, channel_id, thread_id, message_id, kind, actor_user_id, "
                        "attempt, lease_expires_at, status, context_epoch) "
                        "VALUES (:id, :c, :t, :m, :kind, :actor, 1, now() + make_interval(secs => :lease), "
                        "'running', :epoch) RETURNING *"
                    ),
                    {
                        "id": turn_id,
                        "c": channel["id"],
                        "t": thread_id,
                        "m": message_id,
                        "kind": kind,
                        "actor": actor_user_id,
                        "lease": int(lease_seconds),
                        "epoch": channel["context_epoch"],
                    },
                )
                .mappings()
                .one()
            )
        return dict(row)

    def publish_turn(
        self,
        turn_id: str,
        *,
        attempt: int,
        body: str,
        validate: Callable[[dict, dict, list[dict]], tuple[str, dict] | None],
        fed_seq: int | None = None,
    ) -> tuple[dict, dict | None, str | None]:
        with self._engine.begin() as conn:
            turn_row = (
                conn.execute(sa.text("SELECT * FROM chat_channel_turns WHERE id = :id"), {"id": turn_id})
                .mappings()
                .first()
            )
            if turn_row is None:
                raise TurnNotFound(turn_id)
            thread, channel = self._lock_pair(conn, turn_row["thread_id"])
            locked = (
                conn.execute(
                    sa.text(
                        "SELECT *, (lease_expires_at > now()) AS lease_alive FROM chat_channel_turns "
                        "WHERE id = :id FOR UPDATE"
                    ),
                    {"id": turn_id},
                )
                .mappings()
                .one()
            )
            turn = dict(locked)
            if turn["status"] != STATUS_RUNNING or int(turn["attempt"]) != int(attempt) or not turn["lease_alive"]:
                raise TurnFenced(turn_id)
            code = None
            if int(turn["context_epoch"]) != int(channel["context_epoch"]):
                code = "context_epoch_changed"
            else:
                members = self._members(conn, channel["id"])
                refusal = validate(channel, thread, members)
                if refusal is not None:
                    code = refusal[0]
            if code is not None:
                note = self._insert_message(
                    conn,
                    thread,
                    author_kind=AUTHOR_SYSTEM,
                    author_user_id=None,
                    body=f"answer_withheld:{code}",
                    turn_id=turn_id,
                )
                conn.execute(
                    sa.text(
                        "UPDATE chat_channel_turns SET status = 'refused', refusal_code = :code, ended_at = now() "
                        "WHERE id = :id"
                    ),
                    {"code": code, "id": turn_id},
                )
                return self._turn_of(conn, turn_id), note, code
            message = self._insert_message(
                conn,
                thread,
                author_kind=AUTHOR_AGENT,
                author_user_id=None,
                body=body,
                turn_id=turn_id,
                agent_id=channel["agent_id"],
            )
            conn.execute(
                sa.text("UPDATE chat_channel_turns SET status = 'done', ended_at = now() WHERE id = :id"),
                {"id": turn_id},
            )
            if fed_seq is not None:
                conn.execute(
                    sa.text(
                        "UPDATE chat_channel_threads SET seat_fed_seq = GREATEST(seat_fed_seq, :seq) WHERE id = :t"
                    ),
                    {"seq": int(fed_seq), "t": thread["id"]},
                )
            return self._turn_of(conn, turn_id), message, None

    @staticmethod
    def _turn_of(conn: Connection, turn_id: str) -> dict:
        return dict(
            conn.execute(sa.text("SELECT * FROM chat_channel_turns WHERE id = :id"), {"id": turn_id}).mappings().one()
        )

    def end_turn(
        self,
        turn_id: str,
        *,
        attempt: int | None,
        status: str,
        refusal_code: str | None,
        system_note: bool = True,
    ) -> dict | None:
        with self._engine.begin() as conn:
            turn_row = (
                conn.execute(sa.text("SELECT thread_id FROM chat_channel_turns WHERE id = :id"), {"id": turn_id})
                .mappings()
                .first()
            )
            if turn_row is None:
                return None
            thread, _channel = self._lock_pair(conn, turn_row["thread_id"])
            sql = (
                "UPDATE chat_channel_turns SET status = :status, refusal_code = :code, ended_at = now() "
                "WHERE id = :id AND status = 'running'"
            )
            params: dict[str, Any] = {"status": status, "code": refusal_code, "id": turn_id}
            if attempt is not None:
                sql += " AND attempt = :attempt"
                params["attempt"] = int(attempt)
            updated = conn.execute(sa.text(sql + " RETURNING *"), params).mappings().first()
            if updated is None:
                return None
            if system_note:
                self._insert_message(
                    conn,
                    thread,
                    author_kind=AUTHOR_SYSTEM,
                    author_user_id=None,
                    body=f"turn_{status}:{refusal_code or status}",
                    turn_id=turn_id,
                )
            return dict(updated)

    def seat_session_id(self, thread_id: str) -> str | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT id FROM chat_sessions WHERE channel_thread_id = :t AND archived = FALSE"),
                {"t": thread_id},
            ).first()
        return row[0] if row else None

    def previous_turn_status(self, thread_id: str, *, before_turn_id: str) -> str | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT status FROM chat_channel_turns WHERE thread_id = :t AND id <> :id "
                    "AND created_at <= (SELECT created_at FROM chat_channel_turns WHERE id = :id) "
                    "ORDER BY created_at DESC, id DESC LIMIT 1"
                ),
                {"t": thread_id, "id": before_turn_id},
            ).first()
        return row[0] if row else None

    def prepare_seat(
        self,
        *,
        turn_id: str,
        channel_id: str,
        agent_id: str,
        new_session_id: str,
        renew: bool,
        epoch: int,
    ) -> tuple[str, str | None]:
        with self._engine.begin() as conn:
            turn = self._turn_of(conn, turn_id)
            thread = self._lock_thread(conn, turn["thread_id"])
            current = conn.execute(
                sa.text("SELECT id FROM chat_sessions WHERE channel_thread_id = :t AND archived = FALSE"),
                {"t": thread["id"]},
            ).first()
            retired: str | None = None
            if current is not None and not renew:
                seat_id = current[0]
            else:
                if current is not None:
                    retired = current[0]
                    conn.execute(sa.text("DELETE FROM chat_broker_tickets WHERE session_id = :id"), {"id": retired})
                    conn.execute(
                        sa.text(
                            "UPDATE chat_sessions SET archived = TRUE, sandbox_id = NULL, runner_pid = NULL, "
                            "sandbox_paused_at = NULL WHERE id = :id"
                        ),
                        {"id": retired},
                    )
                conn.execute(
                    sa.text(
                        "INSERT INTO chat_sessions (id, user_email, surface, started_at, message_count, archived, "
                        "agent_id, delegation_depth, agent_thread, origin, memory_off, channel_thread_id, test_run_id) "
                        "VALUES (:id, :email, 'channel', now(), 0, FALSE, :agent, 0, 'channel', 'channel', TRUE, :t, "
                        ":test_run_id)"
                    ),
                    {
                        "id": new_session_id,
                        "email": seat_email(channel_id),
                        "agent": agent_id,
                        "t": thread["id"],
                        "test_run_id": stamp_value(),
                    },
                )
                conn.execute(
                    sa.text("UPDATE chat_channel_threads SET seat_fed_seq = 0, seat_epoch = :epoch WHERE id = :t"),
                    {"t": thread["id"], "epoch": int(epoch)},
                )
                seat_id = new_session_id
            conn.execute(
                sa.text("UPDATE chat_channel_turns SET seat_session_id = :s WHERE id = :id"),
                {"s": seat_id, "id": turn_id},
            )
        return seat_id, retired

    def live_seat_ids(self, candidates: list[str]) -> set[str]:
        if not candidates:
            return set()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT id FROM chat_sessions WHERE id = ANY(:ids) AND archived = FALSE "
                    "AND channel_thread_id IS NOT NULL"
                ),
                {"ids": list(candidates)},
            ).all()
        return {r[0] for r in rows}

    def thread_ids_for_agent_turns(self, agent_id: str) -> list[dict]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT t.* FROM chat_channel_turns t JOIN chat_channels c ON c.id = t.channel_id "
                        "WHERE c.agent_id = :a AND t.status = 'running'"
                    ),
                    {"a": agent_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def cancel_running_turns(
        self, *, channel_id: str | None = None, agent_id: str | None = None, code: str
    ) -> list[dict]:
        with self._engine.connect() as conn:
            clauses = ["status = 'running'"]
            params: dict[str, Any] = {}
            if channel_id is not None:
                clauses.append("channel_id = :c")
                params["c"] = channel_id
            if agent_id is not None:
                clauses.append("channel_id IN (SELECT id FROM chat_channels WHERE agent_id = :a)")
                params["a"] = agent_id
            channel_ids = [
                r[0]
                for r in conn.execute(
                    sa.text("SELECT DISTINCT channel_id FROM chat_channel_turns WHERE " + " AND ".join(clauses)),
                    params,
                ).all()
            ]
        cancelled: list[dict] = []
        for cid in sorted(channel_ids):
            with self._engine.begin() as conn:
                self._lock_channel(conn, cid)
                cancelled.extend(self._cancel_in_tx(conn, cid, code))
        return cancelled

    def message_counts(self, thread_ids: list[str]) -> dict[str, int]:
        if not thread_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT id, message_seq FROM chat_channel_threads WHERE id = ANY(:ids)"), {"ids": thread_ids}
            ).all()
        return {r[0]: int(r[1]) for r in rows}

    def read_marks(self, user_id: str, thread_ids: list[str]) -> dict[str, int]:
        if not thread_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT thread_id, last_read_seq FROM chat_channel_read_marks "
                    "WHERE user_id = :u AND thread_id = ANY(:ids)"
                ),
                {"u": user_id, "ids": list(thread_ids)},
            ).all()
        return {str(r[0]): int(r[1]) for r in rows}

    def messages_since_for_threads(
        self, thread_ids: list[str], after_by_thread: dict[str, int], limit: int
    ) -> dict[str, list[dict]]:
        out: dict[str, list[dict]] = {tid: [] for tid in thread_ids}
        if not thread_ids:
            return out
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM (SELECT msg.*, row_number() OVER "
                        "(PARTITION BY msg.thread_id ORDER BY msg.seq DESC) AS newest_rank "
                        "FROM chat_channel_messages msg "
                        "JOIN unnest(CAST(:ids AS text[]), CAST(:afters AS bigint[])) AS f(thread_id, after_seq) "
                        "ON f.thread_id = msg.thread_id AND msg.seq > f.after_seq) ranked "
                        "WHERE newest_rank <= :limit ORDER BY thread_id, seq"
                    ),
                    {
                        "ids": list(thread_ids),
                        "afters": [int(after_by_thread.get(tid, 0)) for tid in thread_ids],
                        "limit": int(limit),
                    },
                )
                .mappings()
                .all()
            )
        for r in rows:
            row = dict(r)
            row.pop("newest_rank", None)
            out.setdefault(row["thread_id"], []).append(row)
        return out
