from __future__ import annotations

import json
import secrets
from collections.abc import Iterable
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

STATUS_PENDING = "pending"
STATUS_ACTIVE = "active"
STATUS_WITHDRAWN = "withdrawn"
STATUS_REMOVED = "removed"
STATUS_BLOCKED = "blocked"
STATUS_REJECTED = "rejected"
LIVE_STATUSES = (STATUS_PENDING, STATUS_ACTIVE)
MODE_FLOOR = "floor"
MODE_CONTRIBUTED = "contributed"
CONTRIBUTORS_MEMBERS = "members"
CONTRIBUTORS_MANAGERS = "managers"


class ContributionNotFound(LookupError):
    pass


class ContributionDuplicate(Exception):
    def __init__(self, existing_id: str) -> None:
        super().__init__(existing_id)
        self.existing_id = existing_id


class ContributionLimitReached(Exception):
    def __init__(self, limit: int) -> None:
        super().__init__(f"contribution limit reached: {limit}")
        self.limit = limit


class ContributionNotLive(Exception):
    def __init__(self, status: str) -> None:
        super().__init__(status)
        self.status = status


def _contribution(row: Any) -> dict:
    out = dict(row)
    options = out.get("options")
    if isinstance(options, str):
        out["options"] = json.loads(options) if options else {}
    elif options is None:
        out["options"] = {}
    return out


def _policy(row: Any, channel_id: str) -> dict:
    if row is None:
        return {
            "channel_id": channel_id,
            "allowed_kinds": None,
            "contributors": CONTRIBUTORS_MEMBERS,
            "approval_required": False,
            "updated_by_user_id": None,
            "updated_at": None,
        }
    out = dict(row)
    kinds = out.get("allowed_kinds")
    if isinstance(kinds, str):
        out["allowed_kinds"] = json.loads(kinds) if kinds else None
    return out


class ChatChannelContributionsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def channel_mode(self, channel_id: str) -> str | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT context_mode FROM chat_channels WHERE id = :id"), {"id": channel_id}
            ).first()
        return str(row[0]) if row else None

    def set_channel_mode(self, channel_id: str, mode: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE chat_channels SET context_mode = :m, updated_at = now() WHERE id = :id"),
                {"m": mode, "id": channel_id},
            )

    def modes_for(self, channel_ids: Iterable[str]) -> dict[str, str]:
        ids = sorted(set(channel_ids))
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT id, context_mode FROM chat_channels WHERE id = ANY(:ids)"), {"ids": ids}
            ).all()
        return {r[0]: str(r[1]) for r in rows}

    def get_policy(self, channel_id: str) -> dict:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM chat_channel_context_policy WHERE channel_id = :c"), {"c": channel_id}
                )
                .mappings()
                .first()
            )
        return _policy(row, channel_id)

    def put_policy(
        self,
        channel_id: str,
        *,
        allowed_kinds: list[str] | None,
        contributors: str,
        approval_required: bool,
        updated_by_user_id: str,
    ) -> dict:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO chat_channel_context_policy "
                    "(channel_id, allowed_kinds, contributors, approval_required, updated_by_user_id, updated_at) "
                    "VALUES (:c, CAST(:kinds AS jsonb), :who, :approval, :by, now()) "
                    "ON CONFLICT (channel_id) DO UPDATE SET allowed_kinds = EXCLUDED.allowed_kinds, "
                    "contributors = EXCLUDED.contributors, approval_required = EXCLUDED.approval_required, "
                    "updated_by_user_id = EXCLUDED.updated_by_user_id, updated_at = now()"
                ),
                {
                    "c": channel_id,
                    "kinds": json.dumps(allowed_kinds) if allowed_kinds is not None else None,
                    "who": contributors,
                    "approval": bool(approval_required),
                    "by": updated_by_user_id,
                },
            )
        return self.get_policy(channel_id)

    def list_blocks(self, channel_id: str) -> list[dict]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM chat_channel_context_blocks WHERE channel_id = :c ORDER BY created_at, kind, ref_id"
                    ),
                    {"c": channel_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def add_block(self, channel_id: str, *, kind: str, ref_id: str, reason: str | None, by_user_id: str) -> list[dict]:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO chat_channel_context_blocks (channel_id, kind, ref_id, reason, blocked_by_user_id) "
                    "VALUES (:c, :k, :r, :reason, :by) ON CONFLICT (channel_id, kind, ref_id) DO UPDATE SET "
                    "reason = EXCLUDED.reason, blocked_by_user_id = EXCLUDED.blocked_by_user_id"
                ),
                {"c": channel_id, "k": kind, "r": ref_id, "reason": reason, "by": by_user_id},
            )
            rows = (
                conn.execute(
                    sa.text(
                        "UPDATE chat_channel_contributions SET status = 'blocked', status_reason = 'blocked_by_policy', "
                        "status_changed_by_user_id = :by, status_changed_at = now(), updated_at = now() "
                        "WHERE channel_id = :c AND kind = :k AND ref_id = :r AND status IN ('pending', 'active') "
                        "RETURNING *"
                    ),
                    {"c": channel_id, "k": kind, "r": ref_id, "by": by_user_id},
                )
                .mappings()
                .all()
            )
        return [_contribution(r) for r in rows]

    def remove_block(self, channel_id: str, *, kind: str, ref_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("DELETE FROM chat_channel_context_blocks WHERE channel_id = :c AND kind = :k AND ref_id = :r"),
                {"c": channel_id, "k": kind, "r": ref_id},
            )
        return bool(result.rowcount)

    def is_blocked(self, channel_id: str, kind: str, ref_id: str | None) -> bool:
        if not ref_id:
            return False
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT 1 FROM chat_channel_context_blocks WHERE channel_id = :c AND kind = :k AND ref_id = :r"
                ),
                {"c": channel_id, "k": kind, "r": ref_id},
            ).first()
        return row is not None

    def add(
        self,
        channel_id: str,
        *,
        kind: str,
        ref_id: str | None,
        title: str,
        body: str | None,
        options: dict,
        contributed_by_user_id: str,
        status: str,
        max_live: int,
    ) -> dict:
        contribution_id = f"cc_{secrets.token_hex(8)}"
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT id FROM chat_channels WHERE id = :c FOR UPDATE"), {"c": channel_id})
            if ref_id:
                existing = conn.execute(
                    sa.text(
                        "SELECT id FROM chat_channel_contributions WHERE channel_id = :c AND kind = :k AND ref_id = :r "
                        "AND status IN ('pending', 'active')"
                    ),
                    {"c": channel_id, "k": kind, "r": ref_id},
                ).first()
                if existing is not None:
                    raise ContributionDuplicate(existing[0])
            live = conn.execute(
                sa.text(
                    "SELECT count(*) FROM chat_channel_contributions WHERE channel_id = :c "
                    "AND status IN ('pending', 'active')"
                ),
                {"c": channel_id},
            ).scalar_one()
            if int(live) >= max_live:
                raise ContributionLimitReached(max_live)
            conn.execute(
                sa.text(
                    "INSERT INTO chat_channel_contributions "
                    "(id, channel_id, kind, ref_id, title, body, options, contributed_by_user_id, status) "
                    "VALUES (:id, :c, :k, :r, :title, :body, CAST(:options AS jsonb), :by, :status)"
                ),
                {
                    "id": contribution_id,
                    "c": channel_id,
                    "k": kind,
                    "r": ref_id,
                    "title": title,
                    "body": body,
                    "options": json.dumps(options or {}),
                    "by": contributed_by_user_id,
                    "status": status,
                },
            )
        found = self.get(contribution_id)
        assert found is not None
        return found

    def get(self, contribution_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM chat_channel_contributions WHERE id = :id"), {"id": contribution_id}
                )
                .mappings()
                .first()
            )
        return _contribution(row) if row else None

    def list_for_channel(self, channel_id: str, *, include_ended: bool = False) -> list[dict]:
        sql = "SELECT * FROM chat_channel_contributions WHERE channel_id = :c"
        if not include_ended:
            sql += " AND status IN ('pending', 'active')"
        sql += " ORDER BY created_at, id"
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), {"c": channel_id}).mappings().all()
        return [_contribution(r) for r in rows]

    def update_options(
        self, contribution_id: str, *, title: str | None, body: str | None, options: dict | None
    ) -> dict:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text("SELECT status FROM chat_channel_contributions WHERE id = :id FOR UPDATE"),
                {"id": contribution_id},
            ).first()
            if row is None:
                raise ContributionNotFound(contribution_id)
            if row[0] not in LIVE_STATUSES:
                raise ContributionNotLive(str(row[0]))
            conn.execute(
                sa.text(
                    "UPDATE chat_channel_contributions SET title = COALESCE(:title, title), "
                    "body = COALESCE(:body, body), "
                    "options = COALESCE(CAST(:options AS jsonb), options), updated_at = now() WHERE id = :id"
                ),
                {
                    "id": contribution_id,
                    "title": title,
                    "body": body,
                    "options": json.dumps(options) if options is not None else None,
                },
            )
        found = self.get(contribution_id)
        assert found is not None
        return found

    def set_status(
        self,
        contribution_id: str,
        *,
        status: str,
        reason: str | None,
        by_user_id: str | None,
        only_from: tuple[str, ...] = LIVE_STATUSES,
    ) -> dict:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text("SELECT status FROM chat_channel_contributions WHERE id = :id FOR UPDATE"),
                {"id": contribution_id},
            ).first()
            if row is None:
                raise ContributionNotFound(contribution_id)
            if row[0] not in only_from:
                raise ContributionNotLive(str(row[0]))
            conn.execute(
                sa.text(
                    "UPDATE chat_channel_contributions SET status = :s, status_reason = :reason, "
                    "status_changed_by_user_id = :by, status_changed_at = now(), updated_at = now() WHERE id = :id"
                ),
                {"id": contribution_id, "s": status, "reason": reason, "by": by_user_id},
            )
        found = self.get(contribution_id)
        assert found is not None
        return found

    def end_for_contributor(self, channel_id: str, user_id: str, *, reason: str, by_user_id: str | None) -> list[dict]:
        with self._engine.begin() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "UPDATE chat_channel_contributions SET status = 'withdrawn', status_reason = :reason, "
                        "status_changed_by_user_id = :by, status_changed_at = now(), updated_at = now() "
                        "WHERE channel_id = :c AND contributed_by_user_id = :u AND status IN ('pending', 'active') "
                        "RETURNING *"
                    ),
                    {"c": channel_id, "u": user_id, "reason": reason, "by": by_user_id},
                )
                .mappings()
                .all()
            )
        return [_contribution(r) for r in rows]

    def end_kind(self, channel_id: str, kinds: Iterable[str], *, reason: str, by_user_id: str | None) -> list[dict]:
        wanted = sorted(set(kinds))
        if not wanted:
            return []
        with self._engine.begin() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "UPDATE chat_channel_contributions SET status = 'blocked', status_reason = :reason, "
                        "status_changed_by_user_id = :by, status_changed_at = now(), updated_at = now() "
                        "WHERE channel_id = :c AND kind = ANY(:kinds) AND status IN ('pending', 'active') RETURNING *"
                    ),
                    {"c": channel_id, "kinds": wanted, "reason": reason, "by": by_user_id},
                )
                .mappings()
                .all()
            )
        return [_contribution(r) for r in rows]

    def record_use(self, contribution_id: str, *, turn_id: str, actor_user_id: str | None) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO chat_channel_contribution_uses (contribution_id, turn_id, actor_user_id) "
                    "VALUES (:cid, :t, :a) ON CONFLICT (contribution_id, turn_id) DO UPDATE SET "
                    "uses = chat_channel_contribution_uses.uses + 1, last_used_at = now()"
                ),
                {"cid": contribution_id, "t": turn_id, "a": actor_user_id},
            )

    def use_summary(self, contribution_ids: Iterable[str]) -> dict[str, dict]:
        ids = sorted(set(contribution_ids))
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT contribution_id, sum(uses) AS uses, count(*) AS turns, max(last_used_at) AS last_used_at "
                        "FROM chat_channel_contribution_uses WHERE contribution_id = ANY(:ids) GROUP BY contribution_id"
                    ),
                    {"ids": ids},
                )
                .mappings()
                .all()
            )
        return {
            r["contribution_id"]: {"uses": int(r["uses"]), "turns": int(r["turns"]), "last_used_at": r["last_used_at"]}
            for r in rows
        }

    def uses_for_turns(self, turn_ids: Iterable[str]) -> dict[str, list[str]]:
        ids = sorted({t for t in turn_ids if t})
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT turn_id, contribution_id FROM chat_channel_contribution_uses WHERE turn_id = ANY(:ids) "
                    "ORDER BY first_used_at"
                ),
                {"ids": ids},
            ).all()
        out: dict[str, list[str]] = {}
        for turn_id, contribution_id in rows:
            out.setdefault(turn_id, []).append(contribution_id)
        return out

    def get_memory_note(self, item_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT i.id, i.status, i.scope_kind, i.scope_user_id, i.scope_agent_id, r.title, r.statement "
                        "FROM memory_items i JOIN memory_item_revisions r "
                        "ON r.item_id = i.id AND r.revision = i.current_revision WHERE i.id = :id"
                    ),
                    {"id": item_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def list_personal_notes(self, user_id: str, *, limit: int = 200) -> list[dict]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT i.id, r.title FROM memory_items i JOIN memory_item_revisions r "
                        "ON r.item_id = i.id AND r.revision = i.current_revision "
                        "WHERE i.status = 'active' AND i.scope_user_id = :u AND i.scope_kind IN ('user', 'agent_user') "
                        "ORDER BY i.updated_at DESC LIMIT :limit"
                    ),
                    {"u": user_id, "limit": limit},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def list_uploads(self, owner_email: str, *, limit: int = 100) -> list[dict]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT id, filename, created_at FROM chat_uploads WHERE owner_email = :e "
                        "ORDER BY created_at DESC LIMIT :limit"
                    ),
                    {"e": owner_email, "limit": limit},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def list_store_entities(self, user_id: str, entity_type: str, *, limit: int = 200) -> list[dict]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT id, name, description, owner_user_id, visibility_status FROM store_entities "
                        "WHERE type = :t AND archived_at IS NULL "
                        "AND (owner_user_id = :u OR visibility_status = 'approved') "
                        "ORDER BY (owner_user_id = :u) DESC, lower(name) LIMIT :limit"
                    ),
                    {"t": entity_type, "u": user_id, "limit": limit},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]
