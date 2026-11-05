from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0475_copilot_background_runs"
down_revision = "0474_chat_early_admission"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL statement_timeout = '120s'")
    op.create_table(
        "copilot_background_runs",
        sa.Column("job_id", sa.String(), primary_key=True),
        sa.Column("run_id", sa.String(), nullable=False, unique=True),
        sa.Column("parent_session_id", sa.String(), nullable=False),
        sa.Column("parent_turn_id", sa.String(), nullable=False),
        sa.Column("actor_user_id", sa.String(), nullable=False),
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("invocation_id", sa.String(), nullable=False),
        sa.Column("goal_digest", sa.String(64), nullable=False),
        sa.Column("owner_gateway", sa.String(), nullable=False),
        sa.Column("owner_generation", sa.BigInteger(), nullable=False),
        sa.Column("sandbox_id", sa.String(), nullable=False),
        sa.Column("runner_pid", sa.Integer(), nullable=False),
        sa.Column("limits", JSONB(), nullable=False),
        sa.Column("current_session_id", sa.String(), nullable=True, unique=True),
        sa.Column("session_ids", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("updates", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("stop_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("parent_session_id", "parent_turn_id", name="uq_copilot_background_parent_turn"),
        sa.CheckConstraint("goal_digest ~ '^[0-9a-f]{64}$'", name="ck_copilot_background_digest"),
        sa.CheckConstraint(
            "jsonb_typeof(limits) = 'object' AND octet_length(limits::text) <= 4096",
            name="ck_copilot_background_limits",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(session_ids) = 'array' AND jsonb_array_length(session_ids) <= 32",
            name="ck_copilot_background_sessions",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(updates) = 'array' AND jsonb_array_length(updates) <= 32 AND octet_length(updates::text) <= 131072",
            name="ck_copilot_background_updates",
        ),
    )
    op.create_index("idx_copilot_background_parent", "copilot_background_runs", ["parent_session_id", "created_at"])
    op.create_index(
        "idx_copilot_background_sessions", "copilot_background_runs", ["session_ids"], postgresql_using="gin"
    )
    op.drop_constraint("ck_agent_job_deliveries_destination_type", "agent_job_deliveries", type_="check")
    op.create_check_constraint(
        "ck_agent_job_deliveries_destination_type",
        "agent_job_deliveries",
        "destination_type IN ('webhook', 'watch_relay', 'background_topic')",
    )


def downgrade() -> None:
    if (
        op.get_bind()
        .execute(sa.text("SELECT 1 FROM agent_job_deliveries WHERE destination_type='background_topic' LIMIT 1"))
        .first()
    ):
        raise RuntimeError("Retire background result deliveries before downgrading")
    op.drop_constraint("ck_agent_job_deliveries_destination_type", "agent_job_deliveries", type_="check")
    op.create_check_constraint(
        "ck_agent_job_deliveries_destination_type",
        "agent_job_deliveries",
        "destination_type IN ('webhook', 'watch_relay')",
    )
    op.drop_table("copilot_background_runs")
