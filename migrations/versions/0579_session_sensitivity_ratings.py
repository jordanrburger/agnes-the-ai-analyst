from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0579_session_sensitivity_ratings"
down_revision: str | Sequence[str] | None = "0578_session_owner_restricted"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_EMPTY_OBJECT = sa.text("'{}'::jsonb")
_EMPTY_ARRAY = sa.text("'[]'::jsonb")


def upgrade() -> None:
    op.drop_constraint("ck_session_classification_decision", "session_classification", type_="check")
    op.drop_constraint("ck_session_classification_override", "session_classification", type_="check")
    op.execute(
        "update session_classification set decision = case decision "
        "when 'restricted' then 'restrict' when 'not_saved' then 'erase' else decision end, "
        "override_decision = case override_decision "
        "when 'restricted' then 'restrict' when 'not_saved' then 'erase' else override_decision end"
    )
    op.add_column("session_classification", sa.Column("provider", sa.String(), nullable=True))
    op.add_column(
        "session_classification",
        sa.Column("status", sa.String(), nullable=False, server_default="pending"),
    )
    op.add_column(
        "session_classification", sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0"))
    )
    op.add_column("session_classification", sa.Column("error", sa.String(), nullable=True))
    op.add_column(
        "session_classification",
        sa.Column("error_mark", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "session_classification",
        sa.Column("categories", postgresql.JSONB(), nullable=False, server_default=_EMPTY_OBJECT),
    )
    op.add_column(
        "session_classification",
        sa.Column("extras", postgresql.JSONB(), nullable=False, server_default=_EMPTY_OBJECT),
    )
    op.add_column(
        "session_classification",
        sa.Column("versions", postgresql.JSONB(), nullable=False, server_default=_EMPTY_OBJECT),
    )
    op.add_column(
        "session_classification",
        sa.Column("checked", postgresql.JSONB(), nullable=False, server_default=_EMPTY_ARRAY),
    )
    op.add_column(
        "session_classification",
        sa.Column("checked_chars", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.add_column("session_classification", sa.Column("rated_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("session_classification", sa.Column("last_event_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("session_classification", sa.Column("erase_due_at", sa.DateTime(timezone=True), nullable=True))
    op.execute(
        "update session_classification set status = 'ok', rated_at = classified_at, "
        "categories = coalesce((select jsonb_object_agg(s.key, "
        "jsonb_build_object('score', s.value, 'decision', 'no')) "
        "from jsonb_each(session_classification.scores) s), '{}'::jsonb) "
        "where scores <> '{}'::jsonb"
    )
    op.drop_column("session_classification", "scores")
    op.drop_column("session_classification", "reasons")
    op.drop_column("session_classification", "prompt_version")
    op.create_check_constraint(
        "ck_session_classification_decision",
        "session_classification",
        "decision in ('pending', 'normal', 'restrict', 'erase')",
    )
    op.create_check_constraint(
        "ck_session_classification_override",
        "session_classification",
        "override_decision is null or override_decision in ('normal', 'restrict', 'erase')",
    )
    op.create_check_constraint(
        "ck_session_classification_status",
        "session_classification",
        "status in ('pending', 'ok', 'error')",
    )

    op.create_table(
        "session_classification_chunks",
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("thread_id", sa.String(), nullable=False),
        sa.Column("idx", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(), nullable=False),
        sa.Column("chars", sa.Integer(), nullable=False),
        sa.Column("details", postgresql.JSONB(), nullable=False, server_default=_EMPTY_OBJECT),
        sa.Column("rated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.PrimaryKeyConstraint("source", "thread_id", "idx"),
    )
    op.create_table(
        "session_classification_history",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("thread_id", sa.String(), nullable=False),
        sa.Column("rated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("provider", sa.String(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("categories", postgresql.JSONB(), nullable=False, server_default=_EMPTY_OBJECT),
        sa.Column("versions", postgresql.JSONB(), nullable=False, server_default=_EMPTY_OBJECT),
        sa.Column("decision", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_session_classification_history_thread", "session_classification_history", ["source", "thread_id"]
    )
    op.create_table(
        "session_sensitivity_state",
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("value", postgresql.JSONB(), nullable=False, server_default=_EMPTY_OBJECT),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.PrimaryKeyConstraint("key"),
    )


def downgrade() -> None:
    op.drop_table("session_sensitivity_state")
    op.drop_index("ix_session_classification_history_thread", table_name="session_classification_history")
    op.drop_table("session_classification_history")
    op.drop_table("session_classification_chunks")
    op.drop_constraint("ck_session_classification_status", "session_classification", type_="check")
    op.drop_constraint("ck_session_classification_override", "session_classification", type_="check")
    op.drop_constraint("ck_session_classification_decision", "session_classification", type_="check")
    op.add_column(
        "session_classification",
        sa.Column("scores", postgresql.JSONB(), nullable=False, server_default=_EMPTY_OBJECT),
    )
    op.add_column(
        "session_classification",
        sa.Column("reasons", postgresql.JSONB(), nullable=False, server_default=_EMPTY_OBJECT),
    )
    op.add_column("session_classification", sa.Column("prompt_version", sa.Integer(), nullable=True))
    op.execute(
        "update session_classification set scores = coalesce((select jsonb_object_agg(c.key, c.value -> 'score') "
        "from jsonb_each(session_classification.categories) c), '{}'::jsonb)"
    )
    op.execute(
        "update session_classification set "
        "decision = case decision when 'restrict' then 'restricted' when 'erase' then 'not_saved' "
        "when 'pending' then 'restricted' else decision end, "
        "override_decision = case override_decision when 'restrict' then 'restricted' "
        "when 'erase' then 'not_saved' else override_decision end"
    )
    for column in (
        "erase_due_at",
        "last_event_at",
        "rated_at",
        "checked_chars",
        "checked",
        "versions",
        "extras",
        "categories",
        "error_mark",
        "error",
        "attempts",
        "status",
        "provider",
    ):
        op.drop_column("session_classification", column)
    op.create_check_constraint(
        "ck_session_classification_decision",
        "session_classification",
        "decision in ('normal', 'restricted', 'not_saved')",
    )
    op.create_check_constraint(
        "ck_session_classification_override",
        "session_classification",
        "override_decision is null or override_decision in ('normal', 'restricted', 'not_saved')",
    )
