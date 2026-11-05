from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0481_artifact_search_sections"
down_revision: str | None = "0480_artifact_space_rename"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "artifact_search_sections"


def _vector_available(bind: sa.engine.Connection) -> bool:
    try:
        with bind.begin_nested():
            bind.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
    except sa.exc.DBAPIError:
        pass
    return bool(bind.execute(sa.text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")).first())


def upgrade() -> None:
    bind = op.get_bind()
    if _TABLE in set(sa.inspect(bind).get_table_names()):
        return
    embedding = "vector" if _vector_available(bind) else "real[]"
    op.execute(
        sa.text(
            f"""
            CREATE TABLE {_TABLE} (
                artifact_id varchar NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
                page_id varchar NOT NULL DEFAULT '',
                page_version integer NOT NULL DEFAULT 0,
                ordinal integer NOT NULL,
                version_number integer NOT NULL,
                heading_path text NOT NULL DEFAULT '',
                text text NOT NULL,
                embedding {embedding},
                model_fingerprint text NOT NULL,
                index_stamp text NOT NULL DEFAULT '',
                generation bigint NOT NULL,
                indexed_at timestamptz NOT NULL DEFAULT now(),
                PRIMARY KEY (artifact_id, page_id, ordinal)
            )
            """
        )
    )


def downgrade() -> None:
    op.execute(sa.text(f"DROP TABLE IF EXISTS {_TABLE}"))
