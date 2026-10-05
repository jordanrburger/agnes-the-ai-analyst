"""artifacts — usage-telemetry delivery state (spec §2, admin status endpoint).

A single-row singleton (``id = 'default'``) recording what the
``artifacts-usage-telemetry-flush`` worker (Task 5) and the admin "Send
test" endpoint (Task 4) both need to answer ``GET /api/admin/artifacts/
usage-telemetry/status`` honestly: the last successful send, the last
error, whether delivery is currently paused, and the cumulative count of
records the collector rejected through an OTLP ``partialSuccess``. No existing non-secret
key-value store fits a single named, singleton, non-secret operational
counter like this one — ``system_secrets`` is for Fernet-encrypted
credentials (wrong shape and wrong trust boundary), and every existing
per-entity state table (``sync_state``, ``marketplace_registry``, ...) is
keyed on an entity this feature has none of. A tiny dedicated table is the
narrowest fit, following the same "outbox, not overlay" reasoning as
``artifact_usage_events`` itself in migration ``0168``: this is computed
runtime state, not admin-editable configuration, so it does not belong in
``instance.yaml``.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
Alembic is the only schema step, no ``_vN_to_v(N+1)`` in ``src/db.py``.

Revision ID: 0169_usage_telemetry_state
Revises: 0168_artifact_expiry_telemetry
Create Date: 2026-09-26
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0169_usage_telemetry_state"
down_revision: str | None = "0168_artifact_expiry_telemetry"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "artifact_usage_telemetry_state"
_SINGLETON_ID = "default"


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())

    if _TABLE not in tables:
        op.create_table(
            _TABLE,
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("paused", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("consecutive_exhausted_batches", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("rejected_records", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("CURRENT_TIMESTAMP"),
            ),
        )
        op.execute(sa.text(f"INSERT INTO {_TABLE} (id) VALUES (:id)").bindparams(id=_SINGLETON_ID))
    elif "rejected_records" not in {c["name"] for c in insp.get_columns(_TABLE)}:
        # A pre-release database that ran this revision before the column
        # existed (the feature has not shipped; the revision was amended).
        op.add_column(
            _TABLE, sa.Column("rejected_records", sa.BigInteger(), nullable=False, server_default=sa.text("0"))
        )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())
    if _TABLE in tables:
        op.drop_table(_TABLE)
