from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0479_artifact_page_aliases"
down_revision: str | None = "0478_artifact_home_page"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE artifact_page_aliases (
            artifact_id text NOT NULL,
            alias text NOT NULL,
            page_id text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (artifact_id, alias),
            CONSTRAINT ck_artifact_page_aliases_alias CHECK (alias ~ '^ap_[0-9a-f]{32}$'),
            CONSTRAINT fk_artifact_page_aliases_page FOREIGN KEY (artifact_id, page_id)
                REFERENCES artifact_pages (artifact_id, id) ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE INDEX ix_artifact_page_aliases_page ON artifact_page_aliases (artifact_id, page_id)")


def downgrade() -> None:
    count = op.get_bind().exec_driver_sql("SELECT count(*) FROM artifact_page_aliases").scalar()
    if count:
        raise RuntimeError(
            f"refusing to drop artifact_page_aliases: {count} imported page aliases would be lost; "
            "delete the artifacts that carry them first"
        )
    op.execute("DROP TABLE artifact_page_aliases")
