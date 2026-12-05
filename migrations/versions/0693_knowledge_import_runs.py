from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0693_knowledge_import_runs"
down_revision: str | None = "0692_knowledge_import_items"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE knowledge_import_runs (
            id uuid PRIMARY KEY,
            import_id uuid NOT NULL REFERENCES knowledge_imports (id) ON DELETE CASCADE,
            generation integer NOT NULL,
            user_id text NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            space_id text NOT NULL,
            state text NOT NULL,
            phase text NOT NULL DEFAULT 'planning',
            cancel_requested_at timestamptz,
            plan jsonb,
            progress jsonb,
            error text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            finished_at timestamptz,
            CONSTRAINT ck_knowledge_import_runs_state CHECK (state IN ('queued', 'running', 'done', 'failed', 'cancelled')),
            CONSTRAINT ck_knowledge_import_runs_phase CHECK (phase IN ('planning', 'importing'))
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX ux_knowledge_import_runs_active ON knowledge_import_runs (import_id) "
        "WHERE state IN ('queued', 'running')"
    )
    op.execute("CREATE INDEX ix_knowledge_import_runs_import ON knowledge_import_runs (import_id, created_at DESC)")
    op.execute(
        """
        CREATE TABLE knowledge_import_artifacts (
            id uuid PRIMARY KEY,
            import_id uuid NOT NULL REFERENCES knowledge_imports (id) ON DELETE CASCADE,
            run_id uuid NOT NULL REFERENCES knowledge_import_runs (id) ON DELETE CASCADE,
            cloud_id text NOT NULL,
            space_id text NOT NULL,
            root_page_id text NOT NULL,
            part integer NOT NULL,
            ordinal integer NOT NULL,
            title text NOT NULL,
            export_id text NOT NULL,
            members jsonb NOT NULL DEFAULT '[]'::jsonb,
            state text NOT NULL DEFAULT 'planned',
            artifact_id text,
            bundle_sha256 text,
            report jsonb,
            error text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_knowledge_import_artifacts_state CHECK (
                state IN ('planned', 'accepting', 'accepted', 'done', 'failed')),
            CONSTRAINT ux_knowledge_import_artifacts_root UNIQUE (import_id, root_page_id, part)
        )
        """
    )
    op.execute("CREATE INDEX ix_knowledge_import_artifacts_run ON knowledge_import_artifacts (run_id, ordinal)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS knowledge_import_artifacts")
    op.execute("DROP TABLE IF EXISTS knowledge_import_runs")
