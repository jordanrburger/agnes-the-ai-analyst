"""ops label keeps a Vertex model snapshot suffix

Revision ID: 0446_ops_label_model_snapshot
Revises: 0445_llm_calls_error_reason
Create Date: 2026-10-30
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0446_ops_label_model_snapshot"
down_revision: str | Sequence[str] | None = "0445_llm_calls_error_reason"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LABEL_FUNCTION = r"""
CREATE OR REPLACE FUNCTION agnes_ops_label(v text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE
AS $$
SELECT CASE
    WHEN v IS NULL THEN NULL
    WHEN v ~ '^[A-Za-z0-9_.:/-]{1,64}(@[0-9]{8})?$' THEN v
    ELSE 'other'
END
$$
"""

ORIGINAL_FUNCTION = r"""
CREATE OR REPLACE FUNCTION agnes_ops_label(v text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE
AS $$
SELECT CASE
    WHEN v IS NULL THEN NULL
    WHEN v ~ '^[A-Za-z0-9_.:/-]{1,64}$' THEN v
    ELSE 'other'
END
$$
"""


def upgrade() -> None:
    op.execute(LABEL_FUNCTION)


def downgrade() -> None:
    op.execute(ORIGINAL_FUNCTION)
