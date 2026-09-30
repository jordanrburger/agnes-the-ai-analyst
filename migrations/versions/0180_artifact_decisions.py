"""artifacts — decisions, the paper trail of what was decided.

``artifact_decisions`` holds one row per decision recorded against an
artifact: a title, the statement and its rationale (Markdown), an outcome
(``accepted`` / ``rejected`` / ``deferred``), who decided and when, the
version it belongs to, the comment threads it came from and, optionally, the
earlier decision it replaces. "Superseded" is derived from ``supersedes_id``
and is never stored.

Purging an artifact drops its decisions (``ON DELETE CASCADE``); deleting the
decision that replaced another frees the replaced one again (``ON DELETE SET
NULL``). Accounts that wrote or made a decision are nulled, not cascaded: the
record outlives the account.

PG-ONLY (A3 PG-first ratchet): Alembic is the only schema step, no
``_vN_to_v(N+1)`` in ``src/db.py``.

Revision ID: 0180_artifact_decisions
Revises: 0179_agent_runs_attention_tool
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0180_artifact_decisions"
down_revision: str | None = "0179_agent_runs_attention_tool"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "artifact_decisions"


def upgrade() -> None:
    bind = op.get_bind()
    if _TABLE in set(sa.inspect(bind).get_table_names()):
        return
    op.create_table(
        _TABLE,
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("artifact_id", sa.String(), sa.ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("statement", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("rationale", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("outcome", sa.String(), nullable=False),
        sa.Column("decided_by_user_id", sa.String(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("decided_by_name", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=True),
        sa.Column("source_thread_ids", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("supersedes_id", sa.String(), sa.ForeignKey(f"{_TABLE}.id", ondelete="SET NULL"), nullable=True),
        sa.Column("recorded_by", sa.String(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.CheckConstraint("outcome IN ('accepted', 'rejected', 'deferred')", name="ck_artifact_decisions_outcome"),
    )
    op.create_index("ix_artifact_decisions_artifact", _TABLE, ["artifact_id", "decided_at"])
    op.create_index("ix_artifact_decisions_supersedes", _TABLE, ["supersedes_id"])


def downgrade() -> None:
    bind = op.get_bind()
    if _TABLE in set(sa.inspect(bind).get_table_names()):
        op.drop_index("ix_artifact_decisions_supersedes", table_name=_TABLE)
        op.drop_index("ix_artifact_decisions_artifact", table_name=_TABLE)
        op.drop_table(_TABLE)
