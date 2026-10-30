"""standing-instruction capture: ops views fold or leave it out, past usage rows naming its tool are removed

Revision ID: 0450_standing_capture_telemetry
Revises: 0449_knowledge_repo_capture
Create Date: 2026-10-30
"""

from __future__ import annotations

from collections.abc import Sequence
from types import ModuleType

import sqlalchemy as sa
from alembic import op
from alembic.script import ScriptDirectory

revision: str = "0450_standing_capture_telemetry"
down_revision: str | Sequence[str] | None = "0449_knowledge_repo_capture"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NOT_CAPTURE = "COALESCE(purpose, '') <> 'standing_instruction_capture'"
PERSONAL_FOLD = "THEN 'personal_memory' ELSE purpose END"
CAPTURE_FOLD = "THEN 'personal_memory' WHEN purpose = 'standing_instruction_capture' THEN 'completion' ELSE purpose END"
TOOL_NAMES = [
    "remember_standing_instruction",
    "mcp__agnes__remember_standing_instruction",
    "mcp__agnes-foundation__remember_standing_instruction",
    "mcp__host__remember_standing_instruction",
]


def _module(revision_id: str) -> ModuleType:
    return ScriptDirectory.from_config(op.get_context().config).get_revision(revision_id).module


def _previous() -> dict[str, str]:
    views = _module("0379_agnes_ops_views")
    current = _module("0435_ops_memory_cost_columns")._definitions(views)
    return {
        "ops_llm_daily": current["ops_llm_daily"],
        "ops_llm_calls_recent": current["ops_llm_calls_recent"],
        "ops_llm_errors_recent": _module("0445_llm_calls_error_reason")._definition(views),
    }


def _definitions() -> dict[str, str]:
    not_personal = _module("0379_agnes_ops_views").NOT_PERSONAL
    previous = _previous()
    out = {"ops_llm_daily": previous["ops_llm_daily"].replace(PERSONAL_FOLD, CAPTURE_FOLD)}
    for name in ("ops_llm_calls_recent", "ops_llm_errors_recent"):
        out[name] = previous[name].replace(f"AND {not_personal}", f"AND {not_personal} AND {NOT_CAPTURE}")
    for name, select in out.items():
        if select == previous[name]:
            raise RuntimeError(f"{name}: the expected clause was not found")
    return out


def _scrub_usage(bind: sa.engine.Connection) -> None:
    tables = set(sa.inspect(bind).get_table_names())
    if "usage_events" not in tables:
        return
    params = {"names": TOOL_NAMES}
    if "usage_session_summary" in tables:
        bind.execute(
            sa.text(
                "WITH removed AS ("
                "SELECT session_file, "
                "COUNT(*) FILTER (WHERE event_type IN ('tool_use', 'mcp_call', 'subagent')) AS tool_calls, "
                "COUNT(*) FILTER (WHERE event_type = 'mcp_call') AS mcp_calls, "
                "COUNT(*) FILTER (WHERE is_error) AS tool_errors, "
                "COUNT(DISTINCT tool_name) AS distinct_tools "
                "FROM usage_events WHERE tool_name = ANY(:names) GROUP BY session_file) "
                "UPDATE usage_session_summary s SET "
                "tool_calls = GREATEST(s.tool_calls - r.tool_calls, 0), "
                "mcp_calls = GREATEST(s.mcp_calls - r.mcp_calls, 0), "
                "tool_errors = GREATEST(s.tool_errors - r.tool_errors, 0), "
                "distinct_tools = GREATEST(s.distinct_tools - r.distinct_tools, 0) "
                "FROM removed r WHERE s.session_file = r.session_file"
            ),
            params,
        )
    bind.execute(sa.text("DELETE FROM usage_events WHERE tool_name = ANY(:names)"), params)
    if "usage_tool_daily" in tables:
        bind.execute(sa.text("DELETE FROM usage_tool_daily WHERE tool_name = ANY(:names)"), params)


def upgrade() -> None:
    for name, select in _definitions().items():
        op.execute(f"CREATE OR REPLACE VIEW {name} AS {select}")
    _scrub_usage(op.get_bind())


def downgrade() -> None:
    for name, select in _previous().items():
        op.execute(f"CREATE OR REPLACE VIEW {name} AS {select}")
