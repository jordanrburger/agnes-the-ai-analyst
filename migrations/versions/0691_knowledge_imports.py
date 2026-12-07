from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0691_knowledge_imports"
down_revision: str | None = "0690_extraction_run_days"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE knowledge_imports (
            id uuid PRIMARY KEY,
            source text NOT NULL,
            state text NOT NULL,
            created_by text REFERENCES users (id) ON DELETE SET NULL,
            cloud_id text,
            site_url text,
            auth_kind text,
            access_token_enc bytea,
            refresh_token_enc bytea,
            token_expires_at timestamptz,
            token_generation integer NOT NULL DEFAULT 0,
            generation integer NOT NULL DEFAULT 1,
            connected_account text,
            account_id text,
            scopes text,
            progress jsonb,
            report jsonb,
            error text,
            cancel_requested_at timestamptz,
            connected_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            closed_at timestamptz,
            CONSTRAINT ck_knowledge_imports_source CHECK (source IN ('confluence')),
            CONSTRAINT ck_knowledge_imports_state CHECK (state IN (
                'connecting', 'connected', 'inventory_queued', 'inventory_running',
                'needs_reconnect', 'inventory_done', 'inventory_failed', 'closed')),
            CONSTRAINT ck_knowledge_imports_auth_kind CHECK (auth_kind IS NULL OR auth_kind IN ('oauth', 'token')),
            CONSTRAINT ck_knowledge_imports_closed_tokens CHECK (
                state <> 'closed' OR (access_token_enc IS NULL AND refresh_token_enc IS NULL AND closed_at IS NOT NULL))
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX ux_knowledge_imports_open ON knowledge_imports (source) WHERE state <> 'closed'")
    op.execute("CREATE INDEX ix_knowledge_imports_closed ON knowledge_imports (closed_at) WHERE state = 'closed'")
    op.execute(
        """
        CREATE TABLE knowledge_import_flows (
            nonce text PRIMARY KEY,
            import_id uuid NOT NULL REFERENCES knowledge_imports (id) ON DELETE CASCADE,
            generation integer NOT NULL,
            user_id text NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            session_hash text NOT NULL,
            client_id text NOT NULL,
            redirect_uri text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX ix_knowledge_import_flows_import ON knowledge_import_flows (import_id)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS knowledge_import_flows")
    op.execute("DROP TABLE IF EXISTS knowledge_imports")
