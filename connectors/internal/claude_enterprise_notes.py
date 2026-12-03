from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

SESSION_TABLES = ("agnes_sessions", "agnes_sessions_everyone")
TOKEN_TABLES = (*SESSION_TABLES, "agnes_turns")


def _names(table_ids: tuple[str, ...]) -> str:
    return ", ".join(table_ids)


def _appended(text: str | None, note: str) -> str:
    return f"{text} {note}" if text else note


@dataclass(frozen=True)
class ClaudeEnterpriseNotes:
    tables: tuple[str, ...] = ()
    usage_tables: tuple[str, ...] = ()

    def description(self, table_id: str, text: str | None) -> str | None:
        if table_id not in TOKEN_TABLES or not self.usage_tables:
            return text
        account = "claude_account" if table_id in SESSION_TABLES else "agnes_sessions.claude_account"
        return _appended(
            text,
            f"Claude Code tokens of sessions with {account} = 'enterprise_org' are also in "
            f"{_names(self.usage_tables)} (product = 'claude_code'); do not add the two.",
        )

    def column(self, table_id: str, column: str, text: str) -> str:
        if column != "username" or table_id not in SESSION_TABLES or not self.tables:
            return text
        return _appended(
            text,
            f"Joins email of {_names(self.tables)} on lower(username) = lower(email); their user_id is a different id.",
        )


def claude_enterprise_notes(
    rows: Iterable[Mapping[str, Any]], readable: Callable[[str], bool]
) -> ClaudeEnterpriseNotes:
    tables = [r for r in rows if r.get("source_type") == "claude_enterprise" and readable(r["id"])]
    return ClaudeEnterpriseNotes(
        tables=tuple(sorted(r["id"] for r in tables)),
        usage_tables=tuple(sorted(r["id"] for r in tables if r.get("source_table") == "usage_daily")),
    )


def with_claude_enterprise_notes(readable_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    notes = claude_enterprise_notes(readable_rows, lambda _table_id: True)
    return [
        {**row, "description": notes.description(row["id"], row.get("description"))}
        if row.get("id") in TOKEN_TABLES
        else row
        for row in readable_rows
    ]


def claude_enterprise_notes_for(user: dict, conn: Any) -> ClaudeEnterpriseNotes:
    from src.rbac import can_access_table, switched_off_table
    from src.repositories import table_registry_repo

    return claude_enterprise_notes(
        table_registry_repo().list_by_source("claude_enterprise"),
        lambda table_id: can_access_table(user, table_id, conn) and not switched_off_table(table_id),
    )
