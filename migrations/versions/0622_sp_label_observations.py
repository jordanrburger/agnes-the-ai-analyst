"""One row per SharePoint file the Purview sensitivity-label filter read.

Revision ID: 0622_sp_label_observations
Revises: 0621_semantic_translator_version
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0622_sp_label_observations"
down_revision: str | None = "0621_semantic_translator_version"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE sharepoint_label_observations (
            connection_id varchar NOT NULL,
            item_id varchar NOT NULL,
            scope_id varchar NOT NULL,
            drive_id varchar NOT NULL,
            outcome varchar NOT NULL,
            label_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
            http_status integer,
            error_code varchar NOT NULL DEFAULT '',
            latency_ms integer,
            ext varchar NOT NULL DEFAULT '',
            size_bytes bigint,
            ctag varchar,
            etag varchar,
            decision varchar NOT NULL,
            purged_at timestamptz,
            reads integer NOT NULL DEFAULT 1,
            first_seen_at timestamptz NOT NULL DEFAULT now(),
            last_seen_at timestamptz NOT NULL DEFAULT now(),
            prev_label_ids jsonb,
            prev_ctag varchar,
            label_changed_at timestamptz,
            last_conclusive_at timestamptz,
            label_change_ctag_moved boolean,
            PRIMARY KEY (connection_id, item_id)
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_sharepoint_label_observations_outcome ON sharepoint_label_observations (connection_id, outcome)"
    )
    op.execute(
        "CREATE INDEX ix_sharepoint_label_observations_scope ON sharepoint_label_observations (connection_id, scope_id)"
    )
    op.execute(
        "CREATE INDEX ix_sharepoint_label_observations_recent ON sharepoint_label_observations "
        "(connection_id, last_seen_at DESC, item_id)"
    )
    op.execute(
        "CREATE INDEX ix_sharepoint_label_observations_changed ON sharepoint_label_observations "
        "(connection_id, label_changed_at DESC) WHERE label_changed_at IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS sharepoint_label_observations")
