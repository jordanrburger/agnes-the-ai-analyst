"""artifacts — direct, per-user sharing grants and ``expires_at`` (spec §1/§2 Data).

New table ``artifact_user_grants`` carries every stored level (``read`` /
``contribute`` / ``manage``) for one user against one artifact — unlike the
group-scoped ``artifact_grants`` table, which only carries the levels above
plain read because plain read for a group is an ordinary ``resource_grants``
row. A user grant needs no matching ``resource_grants`` row: all three
levels live in this one table.

``artifacts.expires_at`` (§2) is the status-bar expiry: non-null only when
the artifact's status is ``final`` (enforced by ``ArtifactService``, not
here), and cleared on every transition away from ``final``.

``seen_at`` (fix round 1, still unreleased — amended in place, not a new
revision) drives the "New" badge instead of ``artifact_reads``:
``artifact_reads`` is only written when an artifact's ``readership_enabled``
switch is on (spec §3, off by default), so a badge keyed on it would never
clear on most artifacts. ``seen_at`` is set the first time the grantee opens
the artifact through a reader route, independent of that switch, and untouched
by ``replace_user_grants``' UPDATE path — a raised or lowered level does not
reset it (only a brand-new grant starts with it NULL).

``artifacts.presentation`` (fix round 2, still unreleased — amended in place,
not a new revision) is the per-artifact presentation-mode setting: ``off`` (no
"Present" item in the reader menu; the ``#present`` fragment still works),
``available`` (today's behaviour — the default, so every pre-existing
artifact is unchanged), or ``start`` (the reader head opens straight into
presentation mode). Enforced in the database with a ``CHECK`` so a stray
write can never park an unrecognized value.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
Alembic is the only schema step, no ``_vN_to_v(N+1)`` in ``src/db.py``.

Revision ID: 0167_artifact_user_grants
Revises: 0166_merge_upload_graphrename
Create Date: 2026-09-26
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0167_artifact_user_grants"
down_revision: str | None = "0166_merge_upload_graphrename"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "artifact_user_grants"


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())
    if "artifacts" in tables:
        existing = {c["name"] for c in insp.get_columns("artifacts")}
        if "expires_at" not in existing:
            op.add_column("artifacts", sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))
        if "presentation" not in existing:
            op.add_column(
                "artifacts",
                sa.Column("presentation", sa.String(), nullable=False, server_default=sa.text("'available'")),
            )
            op.create_check_constraint(
                "ck_artifacts_presentation",
                "artifacts",
                "presentation IN ('off', 'available', 'start')",
            )
    if _TABLE not in tables and "artifacts" in tables and "users" in tables:
        op.create_table(
            _TABLE,
            sa.Column("artifact_id", sa.String(), sa.ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("level", sa.String(), nullable=False),
            sa.Column("assigned_by", sa.String(), nullable=True),
            sa.Column(
                "assigned_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
            ),
            sa.Column("seen_at", sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint("artifact_id", "user_id"),
            sa.CheckConstraint("level IN ('read', 'contribute', 'manage')", name="ck_artifact_user_grants_level"),
        )
        op.create_index("ix_artifact_user_grants_user", _TABLE, ["user_id"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())
    if _TABLE in tables:
        op.drop_table(_TABLE)
    if "artifacts" in tables:
        existing = {c["name"] for c in insp.get_columns("artifacts")}
        if "presentation" in existing:
            op.drop_constraint("ck_artifacts_presentation", "artifacts", type_="check")
            op.drop_column("artifacts", "presentation")
        if "expires_at" in existing:
            op.drop_column("artifacts", "expires_at")
