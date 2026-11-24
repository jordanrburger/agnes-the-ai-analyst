from __future__ import annotations

import hashlib
import json

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0646_cq_recertified_notices"
down_revision = "0645_session_facets_brain_use"
branch_labels = None
depends_on = None


def _part_hashes(definition: dict) -> dict:
    parts = {
        "sql": definition.get("sql"),
        "parameters": definition.get("parameters") or [],
        "inputs": definition.get("inputs") or [],
        "metric": definition.get("metric_id"),
    }
    return {
        name: hashlib.sha256(
            json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
        ).hexdigest()
        for name, value in parts.items()
    }


def upgrade() -> None:
    op.add_column(
        "certified_query_certifications",
        sa.Column("part_hashes", postgresql.JSONB(), nullable=True),
    )
    op.create_table(
        "certified_query_recertification_notices",
        sa.Column("certification_id", sa.String(), nullable=False),
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["certification_id"], ["certified_query_certifications.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("certification_id", "artifact_id", name="pk_certified_query_recertification_notices"),
    )
    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            "SELECT q.id, q.definition_hash, q.definition FROM certified_queries q WHERE q.deleted_at IS NULL "
            "AND EXISTS (SELECT 1 FROM certified_query_certifications c "
            "WHERE c.certified_query_id = q.id AND c.definition_hash = q.definition_hash)"
        )
    ).all()
    for query_id, definition_hash, definition in rows:
        bind.execute(
            sa.text(
                "UPDATE certified_query_certifications SET part_hashes = CAST(:parts AS JSONB) "
                "WHERE certified_query_id = :id AND definition_hash = :hash"
            ),
            {"parts": json.dumps(_part_hashes(definition)), "id": query_id, "hash": definition_hash},
        )


def downgrade() -> None:
    op.drop_table("certified_query_recertification_notices")
    op.drop_column("certified_query_certifications", "part_hashes")
