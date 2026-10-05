"""bigquery_enforcement_epoch: a counter every BigQuery mode input bumps

Revision ID: 0201_bigquery_enforcement_epoch
Revises: 0200_merge_source_access_core
Create Date: 2026-10-05
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0201_bigquery_enforcement_epoch"
down_revision: str | Sequence[str] | None = "0200_merge_source_access_core"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FUNCTION = """
CREATE OR REPLACE FUNCTION bump_bigquery_enforcement_epoch() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    touched boolean := false;
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        IF OLD.source_type = 'bigquery' THEN
            touched := true;
        END IF;
    END IF;
    IF TG_OP IN ('INSERT', 'UPDATE') THEN
        IF NEW.source_type = 'bigquery' THEN
            touched := true;
        END IF;
    END IF;
    IF touched THEN
        INSERT INTO bigquery_enforcement_epoch (id, token, epoch) VALUES (1, gen_random_uuid()::text, 1)
        ON CONFLICT (id) DO UPDATE SET epoch = bigquery_enforcement_epoch.epoch + 1;
    END IF;
    RETURN NULL;
END
$$
"""

_TRIGGERS = (
    ("trg_table_registry_bigquery_epoch", "table_registry"),
    ("trg_source_connections_bigquery_epoch", "source_connections"),
)


def upgrade() -> None:
    op.create_table(
        "bigquery_enforcement_epoch",
        sa.Column("id", sa.SmallInteger(), primary_key=True),
        sa.Column("token", sa.String(), nullable=False),
        sa.Column("epoch", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.CheckConstraint("id = 1", name="ck_bigquery_enforcement_epoch_single_row"),
    )
    op.execute("INSERT INTO bigquery_enforcement_epoch (id, token, epoch) VALUES (1, gen_random_uuid()::text, 0)")
    op.execute(_FUNCTION)
    for trigger, table in _TRIGGERS:
        op.execute(
            f"CREATE TRIGGER {trigger} AFTER INSERT OR UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION bump_bigquery_enforcement_epoch()"
        )


def downgrade() -> None:
    for trigger, table in _TRIGGERS:
        op.execute(f"DROP TRIGGER IF EXISTS {trigger} ON {table}")
    op.execute("DROP FUNCTION IF EXISTS bump_bigquery_enforcement_epoch()")
    op.drop_table("bigquery_enforcement_epoch")
