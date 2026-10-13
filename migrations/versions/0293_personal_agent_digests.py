"""personal agent daily digests, append-only dispositions and missed-change reports

Revision ID: 0293_personal_agent_digests
Revises: 0292_personal_agent_rule_proposals
Create Date: 2026-10-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0293_personal_agent_digests"
down_revision: str | Sequence[str] | None = "0292_personal_agent_rule_proposals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NOW = sa.text("CURRENT_TIMESTAMP")
_TS = sa.DateTime(timezone=True)
_ORIGIN = "(intent_id IS NOT NULL AND digest_id IS NULL) OR (intent_id IS NULL AND digest_id IS NOT NULL)"


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _columns(table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if "personal_agent_digests" not in existing:
        op.create_table(
            "personal_agent_digests",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("local_date", sa.Date(), nullable=False),
            sa.Column("timezone", sa.String(), nullable=False),
            sa.Column("cutoff_at", _TS, nullable=False),
            sa.Column("state", sa.String(), nullable=False, server_default=sa.text("'composing'")),
            sa.Column("claim_token", sa.String(), nullable=True),
            sa.Column("created_at", _TS, nullable=False, server_default=_NOW),
            sa.Column("delivered_at", _TS, nullable=True),
            sa.CheckConstraint(
                _in("state", ("composing", "ready", "delivered", "empty")), name="ck_personal_agent_digests_state"
            ),
            sa.UniqueConstraint("user_id", "local_date", name="uq_personal_agent_digests_day"),
        )
    if "personal_agent_dispositions" not in existing:
        op.create_table(
            "personal_agent_dispositions",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("batch_id", sa.String(), nullable=False),
            sa.Column("event_id", sa.String(), nullable=False),
            sa.Column("disposition", sa.String(), nullable=False),
            sa.Column("recorded_at", _TS, nullable=False, server_default=_NOW),
            sa.Column("digest_id", sa.String(), nullable=True),
            sa.CheckConstraint(
                _in("disposition", ("messaged", "digest", "unimportant", "inaccessible")),
                name="ck_personal_agent_dispositions_value",
            ),
            sa.UniqueConstraint("batch_id", "event_id", name="uq_personal_agent_dispositions_event"),
        )
        op.create_index(
            "ix_personal_agent_dispositions_user_event", "personal_agent_dispositions", ["user_id", "event_id"]
        )
        op.create_index(
            "ix_personal_agent_dispositions_unclaimed",
            "personal_agent_dispositions",
            ["user_id"],
            postgresql_where=sa.text("digest_id IS NULL"),
        )
    if "personal_agent_missed_reports" not in existing:
        op.create_table(
            "personal_agent_missed_reports",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("event_id", sa.String(), nullable=False),
            sa.Column("created_at", _TS, nullable=False, server_default=_NOW),
            sa.UniqueConstraint("user_id", "event_id", name="uq_personal_agent_missed_reports_event"),
        )
    if "digest_id" not in _columns("personal_agent_digest_items"):
        op.add_column("personal_agent_digest_items", sa.Column("digest_id", sa.String(), nullable=True))
    if "digest_id" not in _columns("personal_agent_outbox"):
        op.alter_column("personal_agent_outbox", "intent_id", existing_type=sa.String(), nullable=True)
        op.add_column(
            "personal_agent_outbox",
            sa.Column(
                "digest_id", sa.String(), sa.ForeignKey("personal_agent_digests.id", ondelete="CASCADE"), nullable=True
            ),
        )
        op.create_unique_constraint("personal_agent_outbox_digest_id_key", "personal_agent_outbox", ["digest_id"])
        op.create_check_constraint("ck_personal_agent_outbox_origin", "personal_agent_outbox", _ORIGIN)


def downgrade() -> None:
    op.drop_constraint("ck_personal_agent_outbox_origin", "personal_agent_outbox", type_="check")
    op.drop_constraint("personal_agent_outbox_digest_id_key", "personal_agent_outbox", type_="unique")
    op.execute("DELETE FROM personal_agent_outbox WHERE intent_id IS NULL")
    op.drop_column("personal_agent_outbox", "digest_id")
    op.alter_column("personal_agent_outbox", "intent_id", existing_type=sa.String(), nullable=False)
    op.drop_column("personal_agent_digest_items", "digest_id")
    op.drop_table("personal_agent_missed_reports")
    op.drop_table("personal_agent_dispositions")
    op.drop_table("personal_agent_digests")
