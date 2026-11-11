from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0526_computers"
down_revision: str | None = "0525_artifact_owner_transfers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE computers (
            id text PRIMARY KEY,
            owner_user_id text NOT NULL,
            name text NOT NULL,
            kind text NOT NULL,
            status text NOT NULL DEFAULT 'stopped',
            incus_name text NOT NULL UNIQUE,
            image text NOT NULL,
            cpus integer,
            memory_mb integer,
            disk_gb integer,
            is_default boolean NOT NULL DEFAULT false,
            access_token_ref text,
            allowed_origins jsonb NOT NULL DEFAULT '[]'::jsonb,
            last_used_at timestamptz,
            created_at timestamptz DEFAULT now(),
            updated_at timestamptz DEFAULT now()
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX ux_computers_default_per_owner ON computers (owner_user_id) WHERE is_default")
    op.execute(
        """
        CREATE TABLE computer_assignments (
            agent_id text PRIMARY KEY,
            computer_id text NOT NULL REFERENCES computers (id) ON DELETE CASCADE,
            assigned_by text,
            created_at timestamptz DEFAULT now()
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS computer_assignments")
    op.execute("DROP TABLE IF EXISTS computers")
