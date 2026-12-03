from __future__ import annotations

import logging
from pathlib import Path
from typing import Any
from urllib.parse import quote

from src.chief_of_staff import provisioning

log = logging.getLogger(__name__)

GUIDE_PATH = Path(__file__).with_name("setup_guide.md")
CONNECTIONS_PAGE = "/settings/connections"
SETTINGS_PAGE = "/me/artifact-updates"
BRIEF_PROMPT = (
    "Write this morning's brief for me. Read my_settings_get for my priorities and tone. From the tools you have, "
    "collect what changed since yesterday's brief in my connected sources (calendar, mail, Slack, Linear, Asana, "
    "GitHub), what waits on me and today's meetings. Lead with what needs me today, then what changed, then the "
    "meetings. Deliver it with post_to_conversation(final=true, sources=[...]) and name any source you could not "
    "read at the end."
)
WHEN_NEW = (
    "your setup has not started yet (no priorities and no routines). In your first reply of this conversation, "
    "offer to set yourself up in one or two sentences and start when your owner agrees. When they decline, "
    "answer what they asked and do not offer it again in this conversation."
)
WHEN_STARTED = "your setup has started, so do not offer it on your own."


def _origin() -> str:
    from app.auth.public_url import public_base_url, shareable_origin

    return (shareable_origin() or public_base_url()).rstrip("/")


def _tool_source_accounts(user: dict[str, Any], origin: str) -> list[dict[str, Any]]:
    from app.services.per_user_connections import connection_statuses, library_connection_href

    out = []
    for source in connection_statuses(user):
        if not source.get("can_act") and not source.get("stored"):
            continue
        oauth = source["auth_kind"] == "oauth"
        if source["has_secret"]:
            state = "active"
        elif source["stored"]:
            state = "expired"
        else:
            state = "not_connected"
        href = (
            f"/api/mcp/sources/{quote(str(source['id']), safe='')}/oauth/authorize"
            if oauth
            else library_connection_href(str(source["id"]))
        )
        out.append(
            {
                "name": source["name"],
                "kind": "tool_source",
                "state": state,
                "connect_url": f"{origin}{href}",
                "connects_by": "sign_in" if oauth else "pasted_token",
            }
        )
    return out


def person_connections(owner_id: str) -> dict[str, Any]:
    from src.repositories import users_repo

    origin = _origin()
    out: dict[str, Any] = {"connections_page": f"{origin}{CONNECTIONS_PAGE}", "accounts": []}
    owner = users_repo().get_by_id(str(owner_id))
    if owner is None:
        return out
    try:
        out["accounts"] = _tool_source_accounts(owner, origin)
    except Exception:
        log.warning("default agent: connections unreadable for %s", owner_id, exc_info=True)
    return out


def _setup_started(agent_row: dict[str, Any]) -> bool:
    from src.repositories import agent_schedules_repo, agent_settings_versions_repo

    if agent_settings_versions_repo().get_priorities(str(agent_row["id"])).strip():
        return True
    return bool(agent_schedules_repo().list_for_agent(str(agent_row["id"])))


def guide_section(agent_row: dict[str, Any]) -> str:
    try:
        if not provisioning.is_chief_of_staff(agent_row):
            return ""
        when = WHEN_STARTED if _setup_started(agent_row) else WHEN_NEW
        text = GUIDE_PATH.read_text(encoding="utf-8")
    except Exception:
        log.warning("default agent: setup guide unavailable for %s", agent_row.get("id"), exc_info=True)
        return ""
    text = (
        text.replace("{{ when }}", when[0].upper() + when[1:])
        .replace("{{ settings_page }}", f"{_origin()}{SETTINGS_PAGE}")
        .replace("{{ brief_prompt }}", BRIEF_PROMPT)
    )
    return f"\n\n{text.strip()}\n"
