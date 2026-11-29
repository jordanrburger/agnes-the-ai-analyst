"""artifact_search_sections keyed by model fingerprint

Revision ID: 0662_artifact_vectors
Revises: 0661_agent_task_outside_origin
Create Date: 2026-11-25
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0662_artifact_vectors"
down_revision = "0661_agent_task_outside_origin"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "artifact_search_sections"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"ALTER TABLE {_TABLE} DROP CONSTRAINT IF EXISTS {_TABLE}_pkey")
    op.execute(f"ALTER TABLE {_TABLE} ADD PRIMARY KEY (artifact_id, page_id, ordinal, model_fingerprint)")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        f"DELETE FROM {_TABLE} a USING {_TABLE} b WHERE a.artifact_id = b.artifact_id AND a.page_id = b.page_id "
        "AND a.ordinal = b.ordinal AND (a.generation, a.model_fingerprint) < (b.generation, b.model_fingerprint)"
    )
    op.execute(f"ALTER TABLE {_TABLE} DROP CONSTRAINT IF EXISTS {_TABLE}_pkey")
    op.execute(f"ALTER TABLE {_TABLE} ADD PRIMARY KEY (artifact_id, page_id, ordinal)")
