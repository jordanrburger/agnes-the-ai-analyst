from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0692_knowledge_import_items"
down_revision: str | None = "0691_knowledge_imports"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE knowledge_import_items (
            import_id uuid NOT NULL REFERENCES knowledge_imports (id) ON DELETE CASCADE,
            kind text NOT NULL,
            source_id text NOT NULL,
            parent_source_id text,
            space_id text,
            title text,
            version integer,
            status text,
            created_at_source timestamptz,
            updated_at_source timestamptz,
            author text,
            size_bytes bigint,
            payload jsonb NOT NULL DEFAULT '{}'::jsonb,
            first_seen_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (import_id, kind, source_id)
        )
        """
    )
    op.execute("CREATE INDEX ix_knowledge_import_items_space ON knowledge_import_items (import_id, kind, space_id)")
    op.execute(
        "CREATE INDEX ix_knowledge_import_items_parent ON knowledge_import_items (import_id, kind, parent_source_id)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS knowledge_import_items")
