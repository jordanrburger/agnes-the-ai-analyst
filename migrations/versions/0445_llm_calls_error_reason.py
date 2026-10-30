"""llm_calls.error_reason: a closed-vocabulary reason for each failed call, exported on ops_llm_errors_recent

Revision ID: 0445_llm_calls_error_reason
Revises: 0444_issue_triage_version
Create Date: 2026-10-30
"""

from __future__ import annotations

from collections.abc import Sequence
from types import ModuleType

import sqlalchemy as sa
from alembic import op
from alembic.script import ScriptDirectory

revision: str = "0445_llm_calls_error_reason"
down_revision: str | Sequence[str] | None = "0444_issue_triage_version"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VIEW = "ops_llm_errors_recent"


def _views_0379() -> ModuleType:
    return ScriptDirectory.from_config(op.get_context().config).get_revision("0379_agnes_ops_views").module


def _definition(base: ModuleType) -> str:
    return f"""
SELECT id,
       created_at,
       agnes_ops_label(workload) AS workload,
       agnes_ops_label(purpose) AS purpose,
       agnes_ops_label(model_requested) AS model,
       agnes_ops_label(error_type) AS error_type,
       http_status,
       latency_ms,
       trace_id,
       span_id,
       job_id,
       agnes_ops_label(error_reason) AS error_reason
FROM llm_calls
WHERE created_at >= agnes_ops_window_start() AND status <> 'ok' AND {base.NOT_PERSONAL}
ORDER BY created_at DESC, id
LIMIT 200
"""


def upgrade() -> None:
    op.add_column("llm_calls", sa.Column("error_reason", sa.String(), nullable=True))
    op.execute(f"CREATE OR REPLACE VIEW {VIEW} AS {_definition(_views_0379())}")


def downgrade() -> None:
    base = _views_0379()
    original = dict(base.VIEWS)[VIEW]
    op.execute(f"DROP VIEW IF EXISTS {VIEW}")
    op.drop_column("llm_calls", "error_reason")
    op.execute(f"CREATE VIEW {VIEW} AS {original}")
