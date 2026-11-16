from __future__ import annotations

from datetime import datetime
from typing import Any

from src.directory.names import with_directory_names
from src.people.hidden import hidden_people
from src.repositories import agent_place_repo, directory_changes_repo
from src.user_identity import normalize_email

DEFAULT_LIMIT = 100
MAX_LIMIT = 500


def changes(since: datetime, limit: int, *, admin: bool) -> list[dict[str, Any]]:
    limit = max(1, min(limit, MAX_LIMIT))
    hidden = hidden_people()
    rows = directory_changes_repo().since(since, limit, sorted(hidden))
    out: list[dict[str, Any]] = [
        {
            "email": r["email"],
            "name": None,
            "kind": r["kind"],
            "before": r["before"],
            "after": r["after"],
            "source": r["source"],
            "at": r["at"],
        }
        for r in rows
    ]
    if admin:
        for agent in agent_place_repo().orphans():
            gone = agent.get("owner_deactivated_at")
            if gone is None or gone < since:
                continue
            owner = normalize_email(agent.get("owner_email"))
            if owner in hidden:
                continue
            out.append(
                {
                    "email": owner,
                    "name": agent.get("owner_name"),
                    "kind": "agent_orphaned",
                    "before": None,
                    "after": {"agent_id": agent["id"], "agent_name": agent.get("name")},
                    "source": None,
                    "at": gone,
                }
            )
    out.sort(key=lambda c: c["at"], reverse=True)
    out = out[:limit]
    with_directory_names(out)
    return out
