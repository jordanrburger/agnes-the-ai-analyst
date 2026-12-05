from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0694_knowledge_import_pages"
down_revision: str | None = "0693_knowledge_import_runs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE knowledge_import_pages (
            cloud_id text NOT NULL,
            source_page_id text NOT NULL,
            artifact_id text NOT NULL REFERENCES artifacts (id) ON DELETE CASCADE,
            page_id text NOT NULL,
            title text NOT NULL,
            import_id uuid NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_knowledge_import_pages PRIMARY KEY (cloud_id, source_page_id)
        )
        """
    )
    op.execute("CREATE INDEX ix_knowledge_import_pages_artifact ON knowledge_import_pages (artifact_id)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS knowledge_import_pages")
