"""The Agents card projection — one function behind the web cards and the CLI.

Spec: §5.7. The /agents page derives status, counts and ownership in
JavaScript today (app/web/templates/agents.html::agentCard / agentCounts /
ownedByHtml); `agnes agent list` derives nothing and the desktop would have
to derive all of it. One server projection is what stops three answers to
"is this agent ready".
"""

from __future__ import annotations

from typing import Any

from app.auth_context import CREDENTIAL_SESSION, AuthContext

#: Why a control is unavailable. `interactive_session_required` is the
#: server's own policy (every mutating /api/v1/agents route takes
#: `require_session_token`, which 403s any PAT); `default_agent_undeletable`
#: is the 400 `DELETE /api/v1/agents/{id}` answers for the seeded agent.
REASON_INTERACTIVE_SESSION_REQUIRED = "interactive_session_required"
REASON_NOT_OWNER = "not_owner"
REASON_DEFAULT_AGENT_UNDELETABLE = "default_agent_undeletable"


def builder_path(agent_id: str) -> str:
    """Where the builder for one agent lives on the web."""
    return f"/agents?open={agent_id}"


def _counts(row: dict[str, Any]) -> dict[str, int]:
    surfaces = row.get("surfaces") or {}
    return {
        "knowledge": len(row.get("knowledge") or []),
        "tools": len(row.get("plugins") or []),
        "surfaces": len([k for k, v in surfaces.items() if v]) if isinstance(surfaces, dict) else len(surfaces),
    }


def _ownership(row: dict[str, Any]) -> dict[str, Any]:
    if row.get("is_default"):
        return {"kind": "default", "owner_name": None}
    if row.get("mine") is False:
        return {"kind": "shared", "owner_name": row.get("owner_name")}
    return {"kind": "mine", "owner_name": None}


def _control(*, allowed: bool, reason: str | None, agent_id: str, interactive: bool) -> dict[str, Any]:
    if allowed and interactive:
        return {"available": True, "location": "native", "reason": None, "path": builder_path(agent_id)}
    return {
        "available": False,
        "location": "browser",
        "reason": reason or (None if interactive else REASON_INTERACTIVE_SESSION_REQUIRED),
        "path": builder_path(agent_id),
    }


def build_agent_card(row: dict[str, Any], auth: AuthContext) -> dict[str, Any]:
    """The card fields for one agent row, for THIS caller's credential."""
    interactive = auth.credential == CREDENTIAL_SESSION
    agent_id = str(row.get("id") or "")
    owns = row.get("mine") is not False
    return {
        "status": "ready" if (row.get("status") or "") == "ready" else "draft",
        "role": row.get("role") or "",
        "counts": _counts(row),
        "slug": row.get("slug") or None,
        "ownership": _ownership(row),
        "management": {
            "edit": _control(
                allowed=owns,
                reason=None if owns else REASON_NOT_OWNER,
                agent_id=agent_id,
                interactive=interactive,
            ),
            "delete": _control(
                allowed=owns and not row.get("is_default"),
                reason=(
                    REASON_DEFAULT_AGENT_UNDELETABLE if row.get("is_default") else (None if owns else REASON_NOT_OWNER)
                ),
                agent_id=agent_id,
                interactive=interactive,
            ),
        },
    }
