"""standing-instruction capture: ops views fold or leave it out, past usage rows and product events naming its tool are removed

Revision ID: 0451_standing_capture_telemetry
Revises: 0450_artifact_spaces
Create Date: 2026-10-30
"""

from __future__ import annotations

from collections.abc import Sequence
from types import ModuleType

import sqlalchemy as sa
from alembic import op
from alembic.script import ScriptDirectory

revision: str = "0451_standing_capture_telemetry"
down_revision: str | Sequence[str] | None = "0450_artifact_spaces"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NOT_CAPTURE = "COALESCE(purpose, '') <> 'standing_instruction_capture'"
PERSONAL_FOLD = "THEN 'personal_memory' ELSE purpose END"
CAPTURE_FOLD = "THEN 'personal_memory' WHEN purpose = 'standing_instruction_capture' THEN 'completion' ELSE purpose END"
TOOL = "remember_standing_instruction"
ALL_TOOLS_COUNTED_FROM = 11
TOOL_CALLED = "event = 'tool.called'"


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


def _tool_names(bind: sa.engine.Connection, table: str, where: str = "TRUE") -> list[str]:
    names = bind.execute(
        sa.text(f"SELECT DISTINCT tool_name FROM {table} WHERE {where} AND tool_name LIKE :pattern ESCAPE '!'"),
        {"pattern": "%" + TOOL.replace("_", "!_")},
    ).scalars()
    return sorted(name for name in names if name.rsplit("__", 1)[-1] == TOOL)


def _scrub_usage(bind: sa.engine.Connection) -> None:
    tables = set(sa.inspect(bind).get_table_names())
    if "usage_events" in tables:
        params = {"names": _tool_names(bind, "usage_events"), "all_tools_from": ALL_TOOLS_COUNTED_FROM}
        if params["names"] and "usage_session_summary" in tables:
            bind.execute(
                sa.text(
                    "WITH removed AS ("
                    "SELECT session_file, "
                    "COUNT(*) FILTER (WHERE event_type IN ('tool_use', 'mcp_call', 'subagent')) AS tool_calls, "
                    "COUNT(*) FILTER (WHERE event_type = 'tool_use') AS plain_tool_calls, "
                    "COUNT(*) FILTER (WHERE event_type = 'mcp_call') AS mcp_calls, "
                    "COUNT(*) FILTER (WHERE is_error) AS tool_errors, "
                    "COUNT(DISTINCT tool_name) AS distinct_tools "
                    "FROM usage_events WHERE tool_name = ANY(:names) GROUP BY session_file) "
                    "UPDATE usage_session_summary s SET "
                    "tool_calls = GREATEST(s.tool_calls - CASE WHEN s.processor_version >= :all_tools_from "
                    "THEN r.tool_calls ELSE r.plain_tool_calls END, 0), "
                    "mcp_calls = GREATEST(s.mcp_calls - r.mcp_calls, 0), "
                    "tool_errors = GREATEST(s.tool_errors - r.tool_errors, 0), "
                    "distinct_tools = GREATEST(s.distinct_tools - r.distinct_tools, 0) "
                    "FROM removed r WHERE s.session_file = r.session_file"
                ),
                params,
            )
        if params["names"]:
            bind.execute(sa.text("DELETE FROM usage_events WHERE tool_name = ANY(:names)"), {"names": params["names"]})
    if "usage_tool_daily" in tables:
        names = _tool_names(bind, "usage_tool_daily")
        if names:
            bind.execute(sa.text("DELETE FROM usage_tool_daily WHERE tool_name = ANY(:names)"), {"names": names})
    if "product_events" in tables:
        names = _tool_names(bind, "product_events", TOOL_CALLED)
        if names:
            bind.execute(
                sa.text(f"DELETE FROM product_events WHERE {TOOL_CALLED} AND tool_name = ANY(:names)"), {"names": names}
            )


def upgrade() -> None:
    for name, select in _definitions().items():
        op.execute(f"CREATE OR REPLACE VIEW {name} AS {select}")
    _scrub_usage(op.get_bind())


def downgrade() -> None:
    for name, select in _previous().items():
        op.execute(f"CREATE OR REPLACE VIEW {name} AS {select}")
