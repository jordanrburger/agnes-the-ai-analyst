"""knowledge_import_verify

Revision ID: 261204_knowledge_import_verify
Revises: 0695_knowledge_import_spaces, 0704_usage_session_user_idx, 261203_chat_model_provider, 261203_wf_task_delivered
Create Date: 2026-12-04
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "261204_knowledge_import_verify"
down_revision: str | Sequence[str] | None = (
    "0695_knowledge_import_spaces",
    "0704_usage_session_user_idx",
    "261203_chat_model_provider",
    "261203_wf_task_delivered",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE knowledge_import_runs DROP CONSTRAINT IF EXISTS ck_knowledge_import_runs_mode")
    op.execute(
        "ALTER TABLE knowledge_import_runs ADD CONSTRAINT ck_knowledge_import_runs_mode "
        "CHECK (mode IN ('import', 'preview', 'verify'))"
    )
    op.execute("ALTER TABLE knowledge_import_runs DROP CONSTRAINT IF EXISTS ck_knowledge_import_runs_phase")
    op.execute(
        "ALTER TABLE knowledge_import_runs ADD CONSTRAINT ck_knowledge_import_runs_phase "
        "CHECK (phase IN ('planning', 'importing', 'reconcile', 'verifying'))"
    )
    op.execute("ALTER TABLE knowledge_import_runs ADD COLUMN IF NOT EXISTS result jsonb")
    op.execute("ALTER TABLE knowledge_import_runs ADD COLUMN IF NOT EXISTS verified_import_run_id uuid")


def downgrade() -> None:
    op.execute("DELETE FROM knowledge_import_runs WHERE mode = 'verify'")
    op.execute("ALTER TABLE knowledge_import_runs DROP COLUMN IF EXISTS verified_import_run_id")
    op.execute("ALTER TABLE knowledge_import_runs DROP COLUMN IF EXISTS result")
    op.execute("ALTER TABLE knowledge_import_runs DROP CONSTRAINT IF EXISTS ck_knowledge_import_runs_phase")
    op.execute(
        "ALTER TABLE knowledge_import_runs ADD CONSTRAINT ck_knowledge_import_runs_phase "
        "CHECK (phase IN ('planning', 'importing', 'reconcile'))"
    )
    op.execute("ALTER TABLE knowledge_import_runs DROP CONSTRAINT IF EXISTS ck_knowledge_import_runs_mode")
    op.execute(
        "ALTER TABLE knowledge_import_runs ADD CONSTRAINT ck_knowledge_import_runs_mode "
        "CHECK (mode IN ('import', 'preview'))"
    )
