from __future__ import annotations

import secrets
from collections.abc import Iterable
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine
from src.chat_channels.context_cache import invalidates_context

KIND_COLLABORATIVE = "collaborative_session"
INVITATION_PENDING = "pending"
INVITATION_ACCEPTED = "accepted"
INVITATION_DECLINED = "declined"
INVITATION_CANCELLED = "cancelled"
QUESTION_OPEN = "open"
QUESTION_ALLOWED = "allowed"
QUESTION_REFUSED = "refused"
QUESTION_CANCELLED = "cancelled"


def _row(mapping: Any) -> dict:
    return dict(mapping)


class CollaborativeSessionsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def create_invitations(
        self,
        channel_id: str,
        user_ids: Iterable[str],
        *,
        invited_by_user_id: str,
        message: str | None,
        drafts: dict[str, str],
    ) -> list[dict]:
        ids: list[str] = []
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT id FROM chat_channels WHERE id = :c FOR UPDATE"), {"c": channel_id})
            for user_id in dict.fromkeys(user_ids):
                invitation_id = f"inv_{secrets.token_hex(8)}"
                conn.execute(
                    sa.text(
                        "INSERT INTO chat_channel_invitations "
                        "(id, channel_id, user_id, invited_by_user_id, message, drafted_guard_rails) "
                        "VALUES (:id, :c, :u, :by, :message, :draft)"
                    ),
                    {
                        "id": invitation_id,
                        "c": channel_id,
                        "u": user_id,
                        "by": invited_by_user_id,
                        "message": message,
                        "draft": drafts.get(user_id),
                    },
                )
                ids.append(invitation_id)
        return [row for row in (self.get_invitation(i) for i in ids) if row is not None]

    def get_invitation(self, invitation_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM chat_channel_invitations WHERE id = :id"), {"id": invitation_id})
                .mappings()
                .first()
            )
        return _row(row) if row else None

    def list_invitations(self, channel_id: str, *, pending_only: bool = False) -> list[dict]:
        sql = "SELECT * FROM chat_channel_invitations WHERE channel_id = :c"
        if pending_only:
            sql += " AND status = 'pending'"
        sql += " ORDER BY created_at, id"
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), {"c": channel_id}).mappings().all()
        return [_row(r) for r in rows]

    def pending_invitations_for_channels(self, channel_ids: Iterable[str]) -> dict[str, int]:
        ids = sorted({c for c in channel_ids if c})
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT channel_id, count(*) AS n FROM chat_channel_invitations "
                    "WHERE channel_id = ANY(:ids) AND status = 'pending' GROUP BY channel_id"
                ),
                {"ids": ids},
            ).all()
        return {str(r[0]): int(r[1]) for r in rows}

    def list_pending_for_user(self, user_id: str) -> list[dict]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT i.*, c.name AS channel_name, c.description AS channel_description, "
                        "c.main_thread_id AS channel_main_thread_id, c.archived_at AS channel_archived_at "
                        "FROM chat_channel_invitations i JOIN chat_channels c ON c.id = i.channel_id "
                        "WHERE i.user_id = :u AND i.status = 'pending' AND c.archived_at IS NULL "
                        "ORDER BY i.created_at DESC, i.id"
                    ),
                    {"u": user_id},
                )
                .mappings()
                .all()
            )
        return [_row(r) for r in rows]

    def answer_invitation(self, invitation_id: str, *, status: str) -> dict | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "UPDATE chat_channel_invitations SET status = :s, answered_at = now() "
                        "WHERE id = :id AND status = 'pending' RETURNING *"
                    ),
                    {"s": status, "id": invitation_id},
                )
                .mappings()
                .first()
            )
        return _row(row) if row else None

    def get_member_guard_rails(self, channel_id: str, user_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM chat_channel_member_guard_rails WHERE channel_id = :c AND user_id = :u"),
                    {"c": channel_id, "u": user_id},
                )
                .mappings()
                .first()
            )
        return _row(row) if row else None

    @invalidates_context
    def put_member_guard_rails(self, channel_id: str, user_id: str, markdown: str) -> dict:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO chat_channel_member_guard_rails (channel_id, user_id, markdown) "
                        "VALUES (:c, :u, :m) ON CONFLICT (channel_id, user_id) DO UPDATE SET "
                        "markdown = EXCLUDED.markdown, updated_at = now() RETURNING *"
                    ),
                    {"c": channel_id, "u": user_id, "m": markdown},
                )
                .mappings()
                .one()
            )
        return _row(row)

    def guard_rails_for_channel(self, channel_id: str) -> dict[str, dict]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text("SELECT * FROM chat_channel_member_guard_rails WHERE channel_id = :c"), {"c": channel_id}
                )
                .mappings()
                .all()
            )
        return {str(r["user_id"]): _row(r) for r in rows}

    def list_for_user(self, user_id: str, *, conversation_id: str | None = None) -> list[dict]:
        sql = (
            "SELECT c.*, m.role AS my_role FROM chat_channels c "
            "JOIN chat_channel_members m ON m.channel_id = c.id AND m.user_id = :u AND m.left_at IS NULL "
            "WHERE c.kind = :kind"
        )
        params: dict[str, Any] = {"u": user_id, "kind": KIND_COLLABORATIVE}
        if conversation_id:
            sql += " AND c.source_conversation_id = :conversation"
            params["conversation"] = conversation_id
        sql += " ORDER BY c.created_at DESC, c.id"
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), params).mappings().all()
        return [_row(r) for r in rows]

    def get_by_conversation(self, conversation_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM chat_channels WHERE source_conversation_id = :s AND kind = :kind "
                        "AND archived_at IS NULL ORDER BY created_at DESC LIMIT 1"
                    ),
                    {"s": conversation_id, "kind": KIND_COLLABORATIVE},
                )
                .mappings()
                .first()
            )
        return _row(row) if row else None

    def last_activity(self, channel_ids: Iterable[str]) -> dict[str, Any]:
        ids = sorted({c for c in channel_ids if c})
        if not ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT channel_id, max(COALESCE(last_message_at, created_at)) FROM chat_channel_threads "
                    "WHERE channel_id = ANY(:ids) GROUP BY channel_id"
                ),
                {"ids": ids},
            ).all()
        return {str(r[0]): r[1] for r in rows}

    def create_request(self, channel_id: str, user_id: str, text: str, created_by_turn_id: str | None) -> dict:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO chat_channel_member_requests (id, channel_id, user_id, text, created_by_turn_id) "
                        "VALUES (:id, :c, :u, :t, :turn) RETURNING *"
                    ),
                    {
                        "id": f"req_{secrets.token_hex(8)}",
                        "c": channel_id,
                        "u": user_id,
                        "t": text,
                        "turn": created_by_turn_id,
                    },
                )
                .mappings()
                .one()
            )
        return _row(row)

    def get_request(self, request_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM chat_channel_member_requests WHERE id = :id"), {"id": request_id})
                .mappings()
                .first()
            )
        return _row(row) if row else None

    def list_requests(self, channel_id: str, *, user_id: str | None = None, status: str | None = None) -> list[dict]:
        sql = "SELECT * FROM chat_channel_member_requests WHERE channel_id = :c"
        params: dict[str, Any] = {"c": channel_id}
        if user_id is not None:
            sql += " AND user_id = :u"
            params["u"] = user_id
        if status is not None:
            sql += " AND status = :s"
            params["s"] = status
        sql += " ORDER BY created_at, id"
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), params).mappings().all()
        return [_row(r) for r in rows]

    def mark_request_done(self, request_id: str) -> dict | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "UPDATE chat_channel_member_requests SET status = 'done', done_at = now() "
                        "WHERE id = :id AND status = 'open' RETURNING *"
                    ),
                    {"id": request_id},
                )
                .mappings()
                .first()
            )
        return _row(row) if row else None

    def record_artifact_grant(
        self, channel_id: str, user_id: str, artifact_id: str, previous_level: str | None
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO chat_channel_artifact_grants (channel_id, user_id, artifact_id, previous_level) "
                    "VALUES (:c, :u, :a, :p) ON CONFLICT (channel_id, user_id, artifact_id) DO NOTHING"
                ),
                {"c": channel_id, "u": user_id, "a": artifact_id, "p": previous_level},
            )

    def get_artifact_grant(self, channel_id: str, user_id: str, artifact_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM chat_channel_artifact_grants WHERE channel_id = :c AND user_id = :u "
                        "AND artifact_id = :a"
                    ),
                    {"c": channel_id, "u": user_id, "a": artifact_id},
                )
                .mappings()
                .first()
            )
        return _row(row) if row else None

    def reopen_invitation(self, invitation_id: str, *, from_status: str) -> dict | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "UPDATE chat_channel_invitations SET status = 'pending', answered_at = NULL "
                        "WHERE id = :id AND status = :s RETURNING *"
                    ),
                    {"id": invitation_id, "s": from_status},
                )
                .mappings()
                .first()
            )
        return _row(row) if row else None

    def take_artifact_grant(self, channel_id: str, user_id: str, artifact_id: str) -> dict | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "DELETE FROM chat_channel_artifact_grants WHERE channel_id = :c AND user_id = :u "
                        "AND artifact_id = :a RETURNING *"
                    ),
                    {"c": channel_id, "u": user_id, "a": artifact_id},
                )
                .mappings()
                .first()
            )
        return _row(row) if row else None
