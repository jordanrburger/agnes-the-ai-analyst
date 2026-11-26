"""revoke credentials left behind by deleted users

Revision ID: 0664_revoke_orphan_credentials
Revises: 0663_chat_admin_changes
Create Date: 2026-11-26
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0664_revoke_orphan_credentials"
down_revision: str | Sequence[str] | None = "0663_chat_admin_changes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        "UPDATE personal_access_tokens t SET revoked_at = CURRENT_TIMESTAMP "
        "WHERE t.revoked_at IS NULL AND NOT EXISTS (SELECT 1 FROM users u WHERE u.id = t.user_id)"
    )
    op.execute(
        "UPDATE oauth_access_tokens t SET revoked_at = CURRENT_TIMESTAMP "
        "WHERE t.revoked_at IS NULL AND t.subject IS NOT NULL AND t.subject NOT LIKE 'agent-session:%' "
        "AND NOT EXISTS (SELECT 1 FROM users u WHERE u.id = t.subject)"
    )
    op.execute(
        "UPDATE oauth_refresh_tokens t SET revoked_at = COALESCE(t.revoked_at, CURRENT_TIMESTAMP), rotated_at = NULL "
        "WHERE (t.revoked_at IS NULL OR t.rotated_at IS NOT NULL) "
        "AND t.subject IS NOT NULL AND t.subject NOT LIKE 'agent-session:%' "
        "AND NOT EXISTS (SELECT 1 FROM users u WHERE u.id = t.subject)"
    )
    op.execute("DELETE FROM mcp_user_oauth_tokens t WHERE NOT EXISTS (SELECT 1 FROM users u WHERE u.id = t.user_id)")
    op.execute("DELETE FROM mcp_user_secrets t WHERE NOT EXISTS (SELECT 1 FROM users u WHERE u.id = t.user_id)")


def downgrade() -> None:
    pass
