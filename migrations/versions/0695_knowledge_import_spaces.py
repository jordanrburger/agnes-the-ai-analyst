from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0695_knowledge_import_spaces"
down_revision: str | None = "0694_knowledge_import_pages"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE knowledge_import_runs DROP CONSTRAINT ck_knowledge_import_runs_phase")
    op.execute(
        "ALTER TABLE knowledge_import_runs ADD CONSTRAINT ck_knowledge_import_runs_phase "
        "CHECK (phase IN ('planning', 'importing', 'reconcile'))"
    )
    op.execute("ALTER TABLE knowledge_import_runs ADD COLUMN mode text NOT NULL DEFAULT 'import'")
    op.execute(
        "ALTER TABLE knowledge_import_runs ADD CONSTRAINT ck_knowledge_import_runs_mode "
        "CHECK (mode IN ('import', 'preview'))"
    )
    op.execute("ALTER TABLE knowledge_import_runs ADD COLUMN plan_digest text")
    op.execute("ALTER TABLE knowledge_import_runs ADD COLUMN bound_plan_id uuid")
    op.execute("ALTER TABLE knowledge_import_artifacts ADD COLUMN role text NOT NULL DEFAULT 'artifact'")
    op.execute(
        "ALTER TABLE knowledge_import_artifacts ADD CONSTRAINT ck_knowledge_import_artifacts_role "
        "CHECK (role IN ('artifact', 'space'))"
    )
    op.execute("ALTER TABLE knowledge_import_artifacts ADD COLUMN parent_key text")
    op.execute("ALTER TABLE knowledge_import_artifacts ADD COLUMN position integer NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE knowledge_import_artifacts ADD COLUMN synthetic boolean NOT NULL DEFAULT false")
    op.execute("ALTER TABLE knowledge_import_artifacts ADD COLUMN fallback boolean NOT NULL DEFAULT false")
    op.execute("ALTER TABLE knowledge_import_artifacts ADD COLUMN curation jsonb")
    op.execute("ALTER TABLE knowledge_import_artifacts ADD COLUMN reconciled_at timestamptz")


def downgrade() -> None:
    for column in ("reconciled_at", "curation", "fallback", "synthetic", "position", "parent_key"):
        op.execute(f"ALTER TABLE knowledge_import_artifacts DROP COLUMN IF EXISTS {column}")
    op.execute("ALTER TABLE knowledge_import_artifacts DROP CONSTRAINT IF EXISTS ck_knowledge_import_artifacts_role")
    op.execute("ALTER TABLE knowledge_import_artifacts DROP COLUMN IF EXISTS role")
    op.execute("ALTER TABLE knowledge_import_runs DROP COLUMN IF EXISTS bound_plan_id")
    op.execute("ALTER TABLE knowledge_import_runs DROP COLUMN IF EXISTS plan_digest")
    op.execute("ALTER TABLE knowledge_import_runs DROP CONSTRAINT IF EXISTS ck_knowledge_import_runs_mode")
    op.execute("ALTER TABLE knowledge_import_runs DROP COLUMN IF EXISTS mode")
    op.execute("ALTER TABLE knowledge_import_runs DROP CONSTRAINT IF EXISTS ck_knowledge_import_runs_phase")
    op.execute(
        "ALTER TABLE knowledge_import_runs ADD CONSTRAINT ck_knowledge_import_runs_phase "
        "CHECK (phase IN ('planning', 'importing'))"
    )
