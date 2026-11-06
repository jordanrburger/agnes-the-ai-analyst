from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0491_artifact_visits"
down_revision: str | None = "0490_artifact_media_conversions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE artifact_visits (
            id uuid PRIMARY KEY,
            artifact_id text NOT NULL REFERENCES artifacts (id) ON DELETE CASCADE,
            page_id text,
            version_number integer,
            utm_source varchar(100),
            utm_medium varchar(100),
            utm_campaign varchar(100),
            utm_term varchar(100),
            utm_content varchar(100),
            seq integer NOT NULL,
            interacted boolean NOT NULL DEFAULT false,
            active_seconds integer NOT NULL DEFAULT 0,
            scroll_max_pct smallint,
            scroll_mode text NOT NULL DEFAULT 'none',
            started_at timestamptz NOT NULL DEFAULT now(),
            admitted_at timestamptz NOT NULL DEFAULT now(),
            last_report_at timestamptz NOT NULL DEFAULT now(),
            closed_at timestamptz,
            webhook_pending boolean NOT NULL DEFAULT false,
            CONSTRAINT ck_artifact_visits_scroll_mode CHECK (scroll_mode IN ('document', 'element', 'none')),
            CONSTRAINT ck_artifact_visits_scroll_pct CHECK (scroll_max_pct BETWEEN 0 AND 100)
        )
        """
    )
    op.execute("CREATE INDEX ix_artifact_visits_closing ON artifact_visits (closed_at, last_report_at)")
    op.execute("CREATE INDEX ix_artifact_visits_artifact ON artifact_visits (artifact_id, started_at)")
    op.execute("CREATE INDEX ix_artifact_visits_admitted ON artifact_visits (artifact_id, admitted_at)")
    op.execute("CREATE INDEX ix_artifact_visits_webhook_pending ON artifact_visits (closed_at) WHERE webhook_pending")


def downgrade() -> None:
    op.execute("DROP TABLE artifact_visits")
