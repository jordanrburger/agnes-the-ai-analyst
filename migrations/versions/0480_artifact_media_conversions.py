from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0480_artifact_media_conversions"
down_revision: str | None = "0479_artifact_rev_properties"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE artifact_media_conversions (
            artifact_id text NOT NULL,
            page_id text NOT NULL,
            publish_token text NOT NULL,
            revision integer NOT NULL,
            converted integer NOT NULL,
            uploaded integer NOT NULL,
            skipped jsonb NOT NULL DEFAULT '{}'::jsonb,
            inline_bytes_removed bigint NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (page_id, publish_token),
            CONSTRAINT fk_artifact_media_conversions_page FOREIGN KEY (artifact_id, page_id)
                REFERENCES artifact_pages (artifact_id, id) ON DELETE CASCADE
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE artifact_media_conversions")
