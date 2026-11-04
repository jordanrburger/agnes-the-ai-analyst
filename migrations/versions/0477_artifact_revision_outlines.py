from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0477_artifact_revision_outlines"
down_revision: str | None = "0476_artifact_revision_links"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE artifact_revision_outlines (
            artifact_id text NOT NULL,
            page_id text NOT NULL,
            revision integer NOT NULL,
            status text NOT NULL,
            source_sha256 text,
            parser_version integer NOT NULL,
            section_count integer NOT NULL DEFAULT 0,
            sections jsonb NOT NULL DEFAULT '[]'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (page_id, revision),
            CONSTRAINT ck_artifact_revision_outlines_status CHECK (status IN ('ok', 'no_source', 'too_many')),
            CONSTRAINT fk_artifact_revision_outlines_page FOREIGN KEY (artifact_id, page_id)
                REFERENCES artifact_pages (artifact_id, id) ON DELETE CASCADE
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE artifact_revision_outlines")
