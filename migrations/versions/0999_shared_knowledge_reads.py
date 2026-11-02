from __future__ import annotations

import logging

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0999_shared_knowledge_reads"
down_revision = "0462_agent_settings_versions"
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)

INDEX = "idx_knowledge_repository_files_shared"
_LARGE_TABLE_ROW_THRESHOLD = 1_000_000
_DEFINITION = "ON knowledge_repository_files (user_id) WHERE federation_scope <> 'none'"


def upgrade() -> None:
    bind = op.get_bind()
    columns = {c["name"] for c in sa.inspect(bind).get_columns("chat_sessions")}
    if "shared_reads" not in columns:
        op.add_column("chat_sessions", sa.Column("shared_reads", JSONB(), nullable=True))
    large = bind.execute(
        sa.text("SELECT EXISTS (SELECT 1 FROM knowledge_repository_files OFFSET :n)"),
        {"n": _LARGE_TABLE_ROW_THRESHOLD},
    ).scalar()
    if large:
        logger.warning(
            "knowledge_repository_files has over %d rows; skipping %s during the startup migration. "
            "Run off-peak: CREATE INDEX CONCURRENTLY IF NOT EXISTS %s %s;",
            _LARGE_TABLE_ROW_THRESHOLD,
            INDEX,
            INDEX,
            _DEFINITION,
        )
        return
    bind.execute(sa.text(f"CREATE INDEX IF NOT EXISTS {INDEX} {_DEFINITION}"))


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {INDEX}")
    op.drop_column("chat_sessions", "shared_reads")
