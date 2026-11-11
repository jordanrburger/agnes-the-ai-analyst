from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0486_artifact_revision_links"
down_revision: str | None = "0485_artifact_page_metadata"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE artifact_revision_link_scans (
            artifact_id text NOT NULL,
            page_id text NOT NULL,
            revision integer NOT NULL,
            truncation text,
            unreadable boolean NOT NULL DEFAULT false,
            done boolean NOT NULL DEFAULT true,
            attempts integer NOT NULL DEFAULT 0,
            retry_at timestamptz,
            scanned_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (page_id, revision),
            CONSTRAINT ck_artifact_revision_link_scans_truncation CHECK (truncation IN ('links', 'budget')),
            CONSTRAINT fk_artifact_revision_link_scans_page FOREIGN KEY (artifact_id, page_id)
                REFERENCES artifact_pages (artifact_id, id) ON DELETE CASCADE
        )
        """
    )
    op.execute(
        """
        CREATE TABLE artifact_revision_links (
            artifact_id text NOT NULL,
            page_id text NOT NULL,
            revision integer NOT NULL,
            ordinal integer NOT NULL,
            target_ref text NOT NULL,
            PRIMARY KEY (page_id, revision, ordinal),
            CONSTRAINT ck_artifact_revision_links_target CHECK (target_ref ~ '^(home|ap_[0-9a-f]{32})$'),
            CONSTRAINT fk_artifact_revision_links_page FOREIGN KEY (artifact_id, page_id)
                REFERENCES artifact_pages (artifact_id, id) ON DELETE CASCADE,
            CONSTRAINT fk_artifact_revision_links_scan FOREIGN KEY (page_id, revision)
                REFERENCES artifact_revision_link_scans (page_id, revision) ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE INDEX ix_artifact_revision_links_target ON artifact_revision_links (artifact_id, target_ref)")


def downgrade() -> None:
    count = op.get_bind().exec_driver_sql("SELECT count(*) FROM artifact_revision_links").scalar()
    if count:
        raise RuntimeError(
            f"refusing to drop artifact_revision_links: {count} stored page links would be lost; "
            "delete the artifacts that carry them first"
        )
    op.execute("DROP TABLE artifact_revision_links")
    op.execute("DROP TABLE artifact_revision_link_scans")
