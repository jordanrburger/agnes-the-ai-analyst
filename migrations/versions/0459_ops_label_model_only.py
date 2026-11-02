"""Revision ID: 0459_ops_label_model_only
Revises: 0458_artifact_collection_map
Create Date: 2026-11-02
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from alembic import op

revision: str = "0459_ops_label_model_only"
down_revision: str | Sequence[str] | None = "0458_artifact_collection_map"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STRICT_LABEL = r"""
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

SNAPSHOT_LABEL = r"""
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

MODEL_LABEL = r"""
CREATE FUNCTION agnes_ops_model_label(v text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE
AS $$
SELECT CASE
    WHEN v ~ '^claude-([0-9]+-)*(haiku|sonnet|opus|fable|mythos)(-[0-9]+)*@[0-9]{8}$' THEN v
    ELSE agnes_ops_label(v)
END
$$
"""

MODEL_COLUMNS = (
    ("ops_llm_daily", "model_requested"),
    ("ops_llm_calls_recent", "model_requested"),
    ("ops_llm_errors_recent", "model_requested"),
    ("ops_sessions_daily", "primary_model"),
    ("ops_sessions_recent", "primary_model"),
)


def _rewrite(old: str, new: str) -> None:
    bind = op.get_bind()
    for view, column in MODEL_COLUMNS:
        definition = bind.exec_driver_sql(f"SELECT pg_get_viewdef('{view}'::regclass, true)").scalar_one()
        pattern = rf"\b{old}\(((?:\w+\.)?{column}(?:::text)?)\)"
        rewritten, count = re.subn(pattern, rf"{new}(\1)", definition)
        assert count >= 1, (view, column)
        op.execute(f"CREATE OR REPLACE VIEW {view} AS {rewritten.rstrip(';')}")


def upgrade() -> None:
    op.execute(STRICT_LABEL)
    op.execute(MODEL_LABEL)
    _rewrite("agnes_ops_label", "agnes_ops_model_label")


def downgrade() -> None:
    _rewrite("agnes_ops_model_label", "agnes_ops_label")
    op.execute("DROP FUNCTION agnes_ops_model_label(text)")
    op.execute(SNAPSHOT_LABEL)
