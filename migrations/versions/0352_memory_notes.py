"""memory notes: every notebook note becomes a memory item in a personal or agent scope

Revision ID: 0352_memory_notes
Revises: 0351_decision_requests
Create Date: 2026-10-18
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0352_memory_notes"
down_revision: str | Sequence[str] | None = "0351_decision_requests"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_REVISION_COLUMNS = (
    "origin",
    "reason",
    "source_session_id",
    "source_turn_id",
    "source_message_id",
    "captured_signal_id",
    "client",
    "client_session_id",
)

_NOTES = """
    SELECT m.*,
           a.owner_user_id AS agent_owner,
           CASE
             WHEN a.is_default THEN 'user'
             WHEN m.shared_at IS NOT NULL THEN 'agent'
             ELSE 'agent_user'
           END AS kind,
           CASE
             WHEN a.is_default THEN a.owner_user_id
             WHEN m.shared_at IS NOT NULL THEN NULL
             ELSE COALESCE(m.written_by_user_id, a.owner_user_id)
           END AS scope_user,
           CASE WHEN a.is_default THEN NULL ELSE m.agent_id END AS scope_agent
    FROM agent_memories m JOIN agents a ON a.id = m.agent_id
"""


def upgrade() -> None:
    op.add_column("memory_items", sa.Column("replaces_item_id", sa.String(), nullable=True))
    op.add_column("memory_items", sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("memory_items", sa.Column("shared_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("memory_items", sa.Column("auto_applied_at", sa.DateTime(timezone=True), nullable=True))
    for name in _REVISION_COLUMNS:
        op.add_column("memory_item_revisions", sa.Column(name, sa.String(), nullable=True))
    op.add_column("memory_item_revisions", sa.Column("observed_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("idx_memory_items_replaces", "memory_items", ["replaces_item_id"])
    op.create_index("idx_memory_item_revisions_session", "memory_item_revisions", ["source_session_id"])
    op.create_table(
        "user_memory_settings",
        sa.Column("user_id", sa.String(), primary_key=True),
        sa.Column("mode", sa.String(), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.CheckConstraint("mode IN ('ask', 'auto', 'off')", name="ck_user_memory_settings_mode"),
    )
    op.execute(
        f"""
        WITH notes AS ({_NOTES})
        INSERT INTO memory_items (id, status, current_revision, provenance, verification, legacy_required,
                                  created_at, updated_at, retired_at, activated_at, shared_at, replaces_item_id,
                                  auto_applied_at, scope_kind, scope_group_id, scope_user_id, scope_agent_id)
        SELECT id,
               CASE status WHEN 'archived' THEN 'retired' ELSE status END,
               1, 'note', 'unverified', false,
               COALESCE(created_at, CURRENT_TIMESTAMP),
               COALESCE(archived_at, activated_at, created_at, CURRENT_TIMESTAMP),
               archived_at, activated_at, shared_at, replaces_id, NULL,
               kind, NULL, scope_user, scope_agent
        FROM notes
        ON CONFLICT (id) DO NOTHING
        """
    )
    op.execute(
        f"""
        WITH notes AS ({_NOTES})
        INSERT INTO memory_item_revisions (id, item_id, revision, title, statement, entities, scope, domain_ids,
                                           proposal_id, created_by, created_at, origin, reason, observed_at,
                                           source_session_id, source_turn_id, source_message_id,
                                           captured_signal_id, client, client_session_id)
        SELECT 'mrev_note_' || n.id, n.id, 1, '', n.content, '[]'::json,
               CASE n.kind
                 WHEN 'user' THEN 'user:' || n.scope_user
                 WHEN 'agent' THEN 'agent:' || n.scope_agent
                 ELSE 'agent:' || n.scope_agent || '/user:' || n.scope_user
               END,
               '[]'::jsonb, NULL, COALESCE(n.written_by_user_id, n.agent_owner),
               COALESCE(n.created_at, CURRENT_TIMESTAMP), n.origin, n.reason, COALESCE(n.created_at, CURRENT_TIMESTAMP),
               n.source_session_id, n.source_turn_id, n.source_message_id,
               (SELECT s.id FROM memory_signals s
                WHERE s.origin = 'personal_capture' AND s.capture_id = n.id ORDER BY s.created_at LIMIT 1),
               n.client, n.client_session_id
        FROM notes n
        WHERE EXISTS (SELECT 1 FROM memory_items i WHERE i.id = n.id AND i.provenance = 'note')
        ON CONFLICT (id) DO NOTHING
        """
    )
    _abort_unless_every_note_arrived()
    op.execute(
        """
        INSERT INTO user_memory_settings (user_id, mode)
        SELECT DISTINCT ON (owner_user_id) owner_user_id,
               CASE memory_write_mode WHEN 'off' THEN 'off' ELSE 'ask' END
        FROM agents
        WHERE is_default AND deleted_at IS NULL AND memory_write_mode IN ('off', 'propose')
        ORDER BY owner_user_id, created_at
        """
    )


_MISSING = """
    SELECT count(*) FROM agent_memories m JOIN agents a ON a.id = m.agent_id
    WHERE NOT EXISTS (
        SELECT 1 FROM memory_items i
        JOIN memory_item_revisions r ON r.item_id = i.id AND r.revision = 1
        WHERE i.id = m.id AND i.provenance = 'note' AND i.current_revision = 1 AND r.statement = m.content
    )
"""


def _abort_unless_every_note_arrived() -> None:
    missing = op.get_bind().execute(sa.text(_MISSING)).scalar_one()
    if missing:
        raise RuntimeError(
            f"0352_memory_notes: {missing} agent_memories row(s) with a live agent did not arrive in memory_items; "
            "the upgrade is rolled back and agent_memories is unchanged"
        )


def downgrade() -> None:
    op.execute("DELETE FROM memory_items WHERE provenance = 'note' AND scope_kind IN ('user', 'agent', 'agent_user')")
    op.drop_table("user_memory_settings")
    op.drop_index("idx_memory_item_revisions_session", table_name="memory_item_revisions")
    op.drop_index("idx_memory_items_replaces", table_name="memory_items")
    op.drop_column("memory_item_revisions", "observed_at")
    for name in reversed(_REVISION_COLUMNS):
        op.drop_column("memory_item_revisions", name)
    for name in ("auto_applied_at", "shared_at", "activated_at", "replaces_item_id"):
        op.drop_column("memory_items", name)
