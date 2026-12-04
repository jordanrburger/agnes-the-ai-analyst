from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

SESSION_TABLES = ("agnes_sessions", "agnes_sessions_everyone")
TOKEN_TABLES = (*SESSION_TABLES, "agnes_turns")


def _appended(text: str | None, note: str) -> str:
    return f"{text} {note}" if text else note


@dataclass(frozen=True)
class ClaudeEnterpriseNotes:
    tables: tuple[str, ...] = ()
    usage_tables: tuple[str, ...] = ()
    policied_tables: tuple[str, ...] = ()

    def description(self, table_id: str, text: str | None) -> str | None:
        if not self.usage_tables:
            return text
        from src.repositories import use_pg

        account = "claude_account" if table_id in SESSION_TABLES else "agnes_sessions.claude_account"
        sessions = (
            f"sessions with {account} = 'enterprise_org'"
            if use_pg()
            else "sessions run on the company's Claude Enterprise organization"
        )
        return _appended(
            text,
            f"Claude Code tokens of {sessions} are also in {', '.join(self.usage_tables)} "
            "(product = 'claude_code') for the days it holds; do not add the two.",
        )

    def column(self, column: str, text: str) -> str:
        if column != "username" or not self.tables:
            return text
        from src.repositories import use_pg

        joinable = [t for t in self.tables if t not in self.policied_tables] if use_pg() else []
        separate = [t for t in self.tables if t not in joinable]
        clauses = [f"Matches email of {', '.join(self.tables)} on lower(username) = lower(email)"]
        if joinable:
            clauses.append(
                f"one SELECT can join {', '.join(joinable)} with this table; put the time filter on this table "
                "in WHERE, qualified with its alias (for example WHERE s.started_at >= now() - INTERVAL 30 DAY)"
            )
        if separate:
            reason = (
                "a registered table with an access policy cannot join a built-in table"
                if use_pg()
                else "one SELECT cannot join a built-in table with a registered one"
            )
            clauses.append(f"query {', '.join(separate)} separately, as {reason}")
        return _appended(text, "; ".join([*clauses, "their user_id is a different id"]) + ".")


def _notes(readable_rows: Iterable[Mapping[str, Any]]) -> ClaudeEnterpriseNotes:
    from src.registry_view_name import view_name_for_registry_row

    tables = [r for r in readable_rows if r.get("source_type") == "claude_enterprise"]
    return ClaudeEnterpriseNotes(
        tables=tuple(sorted(view_name_for_registry_row(r) for r in tables)),
        policied_tables=tuple(sorted(view_name_for_registry_row(r) for r in tables if r.get("access_policy_sql"))),
        usage_tables=tuple(
            sorted(view_name_for_registry_row(r) for r in tables if r.get("source_table") == "usage_daily")
        ),
    )


def _notes_for(user: dict, conn: Any) -> ClaudeEnterpriseNotes:
    from src.rbac import can_access_table
    from src.repositories import table_registry_repo

    return _notes(
        r for r in table_registry_repo().list_by_source("claude_enterprise") if can_access_table(user, r["id"], conn)
    )


def with_claude_enterprise_notes(readable_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    notes = _notes(readable_rows)
    return [
        {**row, "description": notes.description(row["id"], row.get("description"))}
        if row.get("id") in TOKEN_TABLES
        else row
        for row in readable_rows
    ]


def description_with_claude_enterprise_notes(table_id: str, text: str | None, user: dict, conn: Any) -> str | None:
    if table_id not in TOKEN_TABLES:
        return text
    return _notes_for(user, conn).description(table_id, text)


def schema_with_claude_enterprise_notes(payload: dict[str, Any], user: dict, conn: Any) -> dict[str, Any]:
    if payload.get("source_type") != "internal" or payload.get("table_id") not in SESSION_TABLES:
        return payload
    notes = _notes_for(user, conn)
    columns = [
        {**col, "description": notes.column(col["name"], col.get("description") or "")} for col in payload["columns"]
    ]
    return {**payload, "columns": columns}
