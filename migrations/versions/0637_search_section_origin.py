from __future__ import annotations

from alembic import op

revision = "0637_search_section_origin"
down_revision = "0636_outline_source_kind"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE artifact_search_sections ADD COLUMN IF NOT EXISTS origin text")
    op.execute("ALTER TABLE artifact_search_sections ADD COLUMN IF NOT EXISTS section_id text")
    op.execute("ALTER TABLE artifact_search_sections ADD COLUMN IF NOT EXISTS section_sha256 text")
    op.execute("ALTER TABLE artifact_search_sections ADD COLUMN IF NOT EXISTS parser_version integer")


def downgrade() -> None:
    op.execute("ALTER TABLE artifact_search_sections DROP COLUMN IF EXISTS parser_version")
    op.execute("ALTER TABLE artifact_search_sections DROP COLUMN IF EXISTS section_sha256")
    op.execute("ALTER TABLE artifact_search_sections DROP COLUMN IF EXISTS section_id")
    op.execute("ALTER TABLE artifact_search_sections DROP COLUMN IF EXISTS origin")
