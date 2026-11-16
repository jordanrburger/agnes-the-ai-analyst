from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0541_computer_logins"
down_revision: str | None = "0540_computer_hand"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE computer_logins (
            id text PRIMARY KEY,
            computer_id text NOT NULL REFERENCES computers (id) ON DELETE CASCADE,
            origin text NOT NULL,
            label text NOT NULL DEFAULT '',
            username text NOT NULL,
            secret_ref text NOT NULL,
            created_by text,
            created_at timestamptz NOT NULL DEFAULT now(),
            last_used_at timestamptz,
            CONSTRAINT uq_computer_logins_site UNIQUE (computer_id, origin, username)
        )
        """
    )
    op.execute("CREATE INDEX ix_computer_logins_computer ON computer_logins (computer_id)")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_computer_logins_computer")
    op.execute("DROP TABLE IF EXISTS computer_logins")
