from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from src.people.text import fold
from src.repositories import agent_responsibilities_repo, capabilities_repo
from src.repositories.capabilities_pg import LISTED_STATES
from src.repository_errors import CapabilityNameTaken


class CapabilityLimitReached(Exception):
    pass


MAX_RESPONSIBILITIES = 10
RESPONSIBILITY_MAX = 300
BY_AGENT = "agent"


def texts_of(agent_id: str) -> list[str]:
    return [r["text"] for r in agent_responsibilities_repo().for_agents([agent_id]).get(agent_id, [])]


def origins_of(agent_id: str) -> dict[str, str | None]:
    return {
        fold(r["text"]): r["proposed_by"]
        for r in agent_responsibilities_repo().for_agents([agent_id]).get(agent_id, [])
    }


def apply_responsibilities(
    agent_id: str,
    texts: list[str],
    owner_id: str,
    proposed_by: str | None,
    origins: dict[str, str | None] | None = None,
) -> None:
    repo = agent_responsibilities_repo()
    held = {fold(r["text"]): r for r in repo.for_agents([agent_id]).get(agent_id, [])}
    now = datetime.now(UTC)
    items: list[dict[str, Any]] = []
    for text in texts:
        kept = held.get(fold(text))
        if kept is not None and kept["approved_by"]:
            items.append({**kept, "text": text})
        else:
            items.append(
                {
                    "text": text,
                    "proposed_by": (kept or {}).get("proposed_by")
                    or (origins or {}).get(fold(text))
                    or proposed_by
                    or owner_id,
                    "approved_by": owner_id,
                    "approved_at": now,
                }
            )
    repo.replace(agent_id, items)


def responsibilities_view(agent_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    from src.people.hidden import hidden_people, is_hidden

    hidden = hidden_people()
    out: dict[str, list[dict[str, Any]]] = {}
    for agent_id, rows in agent_responsibilities_repo().for_agents(agent_ids).items():
        out[agent_id] = [
            {
                "text": r["text"],
                "proposed_by_agent": r["proposed_by"] == BY_AGENT,
                "approved_by": {
                    "email": r["approved_by_email"],
                    "user_id": r["approved_by"],
                    "name": r["approved_by_name"],
                }
                if r["approved_by"]
                and not is_hidden({"email": r["approved_by_email"], "user_id": r["approved_by"]}, hidden)
                else None,
                "approved_at": r["approved_at"],
            }
            for r in rows
        ]
    return out


def held_capabilities(agent_id: str) -> list[dict[str, Any]]:
    rows = capabilities_repo().for_holders([("agent", agent_id)], LISTED_STATES).get(("agent", agent_id)) or []
    return [{"name": r["name"], "description": r.get("description")} for r in rows]


def proposed_capability_names(agent_id: str) -> list[str]:
    rows = capabilities_repo().for_holders([("agent", agent_id)], ("proposed",)).get(("agent", agent_id), [])
    return [str(r["name"]) for r in rows]


def apply_capabilities(
    agent_id: str, wanted: list[dict[str, Any]], owner_id: str, proposed_before: Iterable[str] = ()
) -> list[dict[str, Any]]:
    from src.people.capabilities import MAX_ACTIVE

    repo = capabilities_repo()
    promoted: list[dict[str, Any]] = []
    held = {
        r["name"].lower(): r
        for r in repo.for_holders([("agent", agent_id)], LISTED_STATES).get(("agent", agent_id), [])
    }
    keep = {item["name"].lower() for item in wanted}
    restore = {name.lower() for name in proposed_before}
    for key, row in held.items():
        if key in keep:
            continue
        if key in restore:
            repo.update(row["id"], expect_states=LISTED_STATES, state="proposed", confirmed_by_holder_at=None)
        else:
            repo.update(row["id"], expect_states=LISTED_STATES, state="retired")
    now = datetime.now(UTC)
    for item in wanted:
        row = held.get(item["name"].lower())
        if row is not None:
            if (row.get("description") or None) != (item.get("description") or None):
                repo.update(row["id"], expect_states=LISTED_STATES, description=item.get("description"))
            continue
        fields = {
            "holder_kind": "agent",
            "holder_id": agent_id,
            "name": item["name"],
            "description": item.get("description"),
            "state": "declared",
            "confirmed_by_holder_at": now,
            "created_by_user_id": owner_id,
        }
        if repo.count_active("agent", agent_id) >= MAX_ACTIVE:
            proposed = repo.for_holders([("agent", agent_id)], ("proposed",)).get(("agent", agent_id), [])
            if not any(r["name"].lower() == item["name"].lower() for r in proposed):
                raise CapabilityLimitReached(item["name"])
        try:
            repo.create(fields)
        except CapabilityNameTaken:
            proposed = repo.for_holders([("agent", agent_id)], ("proposed",)).get(("agent", agent_id), [])
            match = next((r for r in proposed if r["name"].lower() == item["name"].lower()), None)
            if match is None:
                raise
            updated = repo.update(
                match["id"],
                expect_states=("proposed",),
                state="declared",
                confirmed_by_holder_at=now,
                description=item.get("description"),
            )
            if updated is not None:
                promoted.append(updated)
    return promoted
