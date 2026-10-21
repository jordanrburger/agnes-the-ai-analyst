from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.engine import Engine

NOTE_MOVE_TABLES = frozenset({"memory_items", "memory_item_revisions", "user_memory_settings"})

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
    WHERE NOT EXISTS (SELECT 1 FROM memory_items x WHERE x.id = m.id)
"""

_ITEMS = f"""
    WITH notes AS ({_NOTES})
    INSERT INTO memory_items (id, status, current_revision, provenance, verification, legacy_required,
                              created_at, updated_at, retired_at, activated_at, shared_at, replaces_item_id,
                              auto_applied_at, scope_kind, scope_group_id, scope_user_id, scope_agent_id)
    SELECT id, CASE status WHEN 'archived' THEN 'retired' ELSE status END, 1, 'note', 'unverified', false,
           COALESCE(created_at, CURRENT_TIMESTAMP), COALESCE(archived_at, activated_at, created_at, CURRENT_TIMESTAMP),
           archived_at, activated_at, shared_at, replaces_id, NULL, kind, NULL, scope_user, scope_agent
    FROM notes
    ON CONFLICT (id) DO NOTHING
"""

_REVISIONS = """
    INSERT INTO memory_item_revisions (id, item_id, revision, title, statement, entities, scope, domain_ids,
                                       proposal_id, created_by, created_at, origin, reason, observed_at,
                                       source_session_id, source_turn_id, source_message_id,
                                       captured_signal_id, client, client_session_id)
    SELECT 'mrev_note_' || m.id, m.id, 1, '', m.content, '[]'::json,
           CASE i.scope_kind
             WHEN 'user' THEN 'user:' || i.scope_user_id
             WHEN 'agent' THEN 'agent:' || i.scope_agent_id
             ELSE 'agent:' || i.scope_agent_id || '/user:' || i.scope_user_id
           END,
           '[]'::jsonb, NULL, COALESCE(m.written_by_user_id, a.owner_user_id),
           COALESCE(m.created_at, CURRENT_TIMESTAMP), m.origin, m.reason, COALESCE(m.created_at, CURRENT_TIMESTAMP),
           m.source_session_id, m.source_turn_id, m.source_message_id, NULL, m.client, m.client_session_id
    FROM agent_memories m
    JOIN agents a ON a.id = m.agent_id
    JOIN memory_items i ON i.id = m.id AND i.provenance = 'note'
    WHERE NOT EXISTS (SELECT 1 FROM memory_item_revisions r WHERE r.item_id = m.id)
    ON CONFLICT (id) DO NOTHING
"""

_SETTINGS = """
    INSERT INTO user_memory_settings (user_id, mode)
    SELECT DISTINCT ON (owner_user_id) owner_user_id, CASE memory_write_mode WHEN 'off' THEN 'off' ELSE 'ask' END
    FROM agents
    WHERE is_default AND deleted_at IS NULL AND memory_write_mode IN ('off', 'propose')
    ORDER BY owner_user_id, created_at
    ON CONFLICT (user_id) DO NOTHING
"""

_MISSING = """
    SELECT count(*) FROM agent_memories m JOIN agents a ON a.id = m.agent_id
    WHERE NOT EXISTS (
        SELECT 1 FROM memory_items i
        JOIN memory_item_revisions r ON r.item_id = i.id AND r.revision = 1
        WHERE i.id = m.id AND i.provenance = 'note' AND r.statement = m.content
    )
"""


def move_notes(engine: Engine) -> int:
    with engine.begin() as conn:
        moved = int(conn.execute(sa.text(_ITEMS)).rowcount or 0)
        conn.execute(sa.text(_REVISIONS))
        conn.execute(sa.text(_SETTINGS))
        missing = int(conn.execute(sa.text(_MISSING)).scalar_one())
        if missing:
            raise RuntimeError(
                f"{missing} agent_memories row(s) with a live agent did not arrive in memory_items; nothing was moved"
            )
    return moved
