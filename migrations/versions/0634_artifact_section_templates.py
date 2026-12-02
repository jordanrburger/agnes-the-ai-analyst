from __future__ import annotations

from alembic import op

revision = "0634_artifact_section_templates"
down_revision = "0633_data_app_agent_list"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE artifact_search_sections ADD COLUMN IF NOT EXISTS template boolean NOT NULL DEFAULT false"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE artifact_search_sections DROP COLUMN IF EXISTS template")
