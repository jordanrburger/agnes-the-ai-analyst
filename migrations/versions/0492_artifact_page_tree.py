from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0492_artifact_page_tree"
down_revision: str | None = "0491_artifact_visits"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE artifact_pages ADD COLUMN parent_page_id text, ADD COLUMN tree_position integer")
    op.execute(
        "ALTER TABLE artifact_pages ADD CONSTRAINT fk_artifact_pages_tree_parent "
        "FOREIGN KEY (artifact_id, parent_page_id) REFERENCES artifact_pages (artifact_id, id) "
        "ON DELETE SET NULL (parent_page_id)"
    )
    op.execute(
        "ALTER TABLE artifact_pages ADD CONSTRAINT ck_artifact_pages_tree_parent CHECK ("
        "parent_page_id IS NULL OR (parent_page_id <> id AND kind = 'page' "
        "AND parent_page_id <> 'ap_' || md5('home:' || artifact_id)))"
    )
    op.execute("CREATE INDEX ix_artifact_pages_tree_parent ON artifact_pages (artifact_id, parent_page_id)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_artifact_pages_tree_parent")
    op.execute("ALTER TABLE artifact_pages DROP CONSTRAINT IF EXISTS ck_artifact_pages_tree_parent")
    op.execute("ALTER TABLE artifact_pages DROP CONSTRAINT IF EXISTS fk_artifact_pages_tree_parent")
    op.execute("ALTER TABLE artifact_pages DROP COLUMN IF EXISTS tree_position, DROP COLUMN IF EXISTS parent_page_id")
