"""chat_cap_refusals, ops_cap_refusals_recent, ops_llm_user_daily and account_id on ops_llm_calls_recent

Revision ID: 0646_ops_llm_account_id
Revises: 0645_session_facets_brain_use
Create Date: 2026-11-24
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from types import ModuleType

import sqlalchemy as sa
from alembic import op
from alembic.script import ScriptDirectory

revision: str = "0646_ops_llm_account_id"
down_revision: str | Sequence[str] | None = "0645_session_facets_brain_use"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CALLS_VIEW = "ops_llm_calls_recent"
USER_DAILY_VIEW = "ops_llm_user_daily"
REFUSALS_VIEW = "ops_cap_refusals_recent"

CALL_TAIL = r"b\.multiplier < 1::numeric AS batch"
ACCOUNT_COLUMN = ",\n    ( SELECT u.id FROM users u WHERE u.id = llm_calls.user_id AND u.kind = 'human') AS account_id"


def _module(revision_id: str) -> ModuleType:
    return ScriptDirectory.from_config(op.get_context().config).get_revision(revision_id).module


def _user_daily() -> str:
    not_personal = _module("0379_agnes_ops_views").NOT_PERSONAL
    not_capture = _module("0451_standing_capture_telemetry").NOT_CAPTURE
    return f"""
SELECT CAST((c.created_at AT TIME ZONE 'UTC') AS date) AS day,
       u.id AS account_id,
       agnes_ops_label(c.workload) AS workload,
       agnes_ops_model_label(c.model_requested) AS model,
       count(*) AS calls,
       CAST(sum(c.input_tokens) AS bigint) AS input_tokens,
       CAST(sum(c.output_tokens) AS bigint) AS output_tokens,
       CAST(sum(c.cache_read_tokens) AS bigint) AS cache_read_tokens,
       CAST(sum(c.cache_creation_tokens) AS bigint) AS cache_creation_tokens,
       CAST(sum(c.cost_usd) AS double precision) AS cost_usd
FROM (
    SELECT * FROM llm_calls
    WHERE created_at >= agnes_ops_window_start() AND {not_personal} AND {not_capture}
) c
JOIN users u ON u.id = c.user_id AND u.kind = 'human'
GROUP BY 1, 2, 3, 4
"""


REFUSALS = """
SELECT r.id,
       r.created_at,
       r.user_id AS account_id,
       r.cap_usd,
       r.spent_usd,
       agnes_ops_label(r.surface) AS surface,
       agnes_ops_label(r.harness) AS harness
FROM chat_cap_refusals r
WHERE r.created_at >= agnes_ops_window_start()
ORDER BY r.created_at DESC, r.id
LIMIT 2000
"""


def _calls_definition() -> str:
    return op.get_bind().exec_driver_sql(f"SELECT pg_get_viewdef('{CALLS_VIEW}'::regclass, true)").scalar_one()


def upgrade() -> None:
    op.create_table(
        "chat_cap_refusals",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("cap_usd", sa.Float(), nullable=False),
        sa.Column("spent_usd", sa.Float(), nullable=False),
        sa.Column("surface", sa.String(), nullable=True),
        sa.Column("harness", sa.String(), nullable=True),
    )
    op.create_index("idx_chat_cap_refusals_created", "chat_cap_refusals", ["created_at"])
    op.create_index("idx_chat_cap_refusals_user", "chat_cap_refusals", ["user_id"])

    definition = _calls_definition()
    rewritten, count = re.subn(CALL_TAIL, lambda m: m.group(0) + ACCOUNT_COLUMN, definition, count=1)
    assert count == 1, CALLS_VIEW
    op.execute(f"CREATE OR REPLACE VIEW {CALLS_VIEW} AS {rewritten.rstrip(';')}")
    op.execute(f"CREATE VIEW {USER_DAILY_VIEW} AS {_user_daily()}")
    op.execute(f"CREATE VIEW {REFUSALS_VIEW} AS {REFUSALS}")


def downgrade() -> None:
    op.execute(f"DROP VIEW IF EXISTS {REFUSALS_VIEW}")
    op.execute(f"DROP VIEW IF EXISTS {USER_DAILY_VIEW}")
    definition = _calls_definition()
    stripped, count = re.subn(r",\s*\(\s*SELECT u\.id\b.*?\)\s+AS account_id", "", definition, count=1, flags=re.DOTALL)
    assert count == 1, CALLS_VIEW
    op.execute(f"DROP VIEW {CALLS_VIEW}")
    op.execute(f"CREATE VIEW {CALLS_VIEW} AS {stripped.rstrip(';')}")
    op.drop_index("idx_chat_cap_refusals_user", table_name="chat_cap_refusals")
    op.drop_index("idx_chat_cap_refusals_created", table_name="chat_cap_refusals")
    op.drop_table("chat_cap_refusals")
