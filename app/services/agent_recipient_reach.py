"""What a shared agent can reach, phrased for the person using it.

``GET /api/v1/agents/{id}/reach`` is the recipient-side sibling of the admin
share preview: the preview answers "what would this group get" for an
approver, this answers "what does this agent do with MY question" for a
caller. It reuses the preview's resolution (owner access intersected with the
agent's scope, sign-in modes, ``owner_only`` omission) and only projects it
for one caller.

Withholding rule (same principle as ``src/agent_tool_preflight.py``): an item
is named only when the caller could see it themselves (their own grants, or
admin). Anything else is counted in ``hidden_count`` and never named, so the
page cannot be used to learn what exists on the instance. Display data only:
nothing here changes who can run the agent.
"""

from __future__ import annotations

import logging
from typing import Any

from app.services import agent_share_preview as preview_svc

logger = logging.getLogger(__name__)

# preview item type -> the grant resource type that decides whether the caller sees it.
_GRANT_TYPE = {
    "data_package": "data_package",
    "collection": "collection",
    "table": "table",
    "skill": "marketplace_plugin",
    "memory_domain": "memory_domain",
}
_NOUN = {
    "data_package": ("data package", "data packages"),
    "collection": ("collection", "collections"),
    "table": ("table", "tables"),
    "skill": ("skill", "skills"),
    "connection": ("connection", "connections"),
    "memory_domain": ("memory domain", "memory domains"),
}


def hidden_label(types: list[str]) -> str | None:
    """ "1 collection you can’t see", or "N items you can’t see" when mixed."""
    if not types:
        return None
    kinds = set(types)
    if len(kinds) == 1:
        one, many = _NOUN.get(types[0], ("item", "items"))
    else:
        one, many = "item", "items"
    return f"{len(types)} {one if len(types) == 1 else many} you can’t see"


def _readable_memory_domains(caller_id: str, domain_ids: list[str]) -> frozenset[str]:
    """Domains whose notes the caller can actually read.

    A domain grant is additive: it reveals notes restricted to a group, it
    does not hide the rest. So a domain is the caller's when they hold a
    grant on it, or when at least one non-personal note in it is open to
    them by audience (everyone, or one of their groups).
    """
    from src.repositories import (
        knowledge_repo,
        memory_domains_repo,
        resource_grants_repo,
        user_group_members_repo,
    )

    granted = set(resource_grants_repo().list_resource_ids_for_user(caller_id, "memory_domain"))
    visible = {d for d in domain_ids if d in granted}
    rest = [d for d in domain_ids if d not in visible]
    if rest:
        slugs = memory_domains_repo().resolve_ids_to_slugs(rest)
        groups = [f"group:{n}" for n in user_group_members_repo().list_group_names_for_user(caller_id)]
        for domain_id in rest:
            slug = slugs.get(domain_id)
            if slug and knowledge_repo().list_items(
                domain=slug, exclude_personal=True, user_groups=groups, granted_domains=None, limit=1
            ):
                visible.add(domain_id)
    return frozenset(visible)


def _visibility(items: list[dict[str, Any]], caller_id: str, sees_all: bool):
    """A predicate ``(item) -> bool``: may the caller see this item themselves."""
    if sees_all:
        return lambda item: True

    from app.auth.access import _allowed_ids_for_user

    allowed: dict[str, frozenset[str]] = {}
    for item_type, resource_type in _GRANT_TYPE.items():
        if not any(i["type"] == item_type for i in items):
            continue
        try:
            if item_type == "table":
                # What the caller can actually query: analyst access to a
                # table runs through data packages, so a stale raw table
                # grant must not make a table nameable.
                from src.rbac import get_accessible_tables

                tables = get_accessible_tables({"id": caller_id})
                allowed[item_type] = frozenset(str(t) for t in (tables or []))
            elif item_type == "memory_domain":
                allowed[item_type] = _readable_memory_domains(
                    caller_id, [i["id"] for i in items if i["type"] == item_type]
                )
            else:
                allowed[item_type] = _allowed_ids_for_user(caller_id, resource_type)
        except Exception:
            logger.warning("agent reach: grants unreadable for %s", resource_type, exc_info=True)
            allowed[item_type] = frozenset()
    sources = [i["id"] for i in items if i["type"] == "connection"]
    visible_sources: frozenset[str] = frozenset()
    if sources:
        try:
            from app.api.mcp_policy import visible_mcp_source_ids

            visible_sources = visible_mcp_source_ids(caller_id, sources)
        except Exception:
            logger.warning("agent reach: connection visibility unreadable", exc_info=True)

    def visible(item: dict[str, Any]) -> bool:
        if item["type"] == "connection":
            return item["id"] in visible_sources
        return item["id"] in allowed.get(item["type"], frozenset())

    return visible


def build_recipient_reach(agent: dict[str, Any], *, caller_id: str, caller_is_admin: bool) -> dict[str, Any]:
    """The reach projection of ``agent`` for ``caller_id``."""
    from src.repositories import users_repo

    agent_id = str(agent["id"])
    owner_id = str(agent.get("owner_user_id") or "")
    is_owner = bool(owner_id) and owner_id == str(caller_id)
    owner_name = None
    try:
        info = users_repo().get_info_by_ids([owner_id]).get(owner_id) if owner_id else None
        owner_name = (info or {}).get("name") or (info or {}).get("email")
    except Exception:
        logger.warning("agent reach: owner name unreadable for %s", agent_id, exc_info=True)

    out: dict[str, Any] = {
        "agent_id": agent_id,
        "owner_name": owner_name,
        "areas": [],
        "acts_as_owner": [],
        "acts_as_owner_hidden": 0,
    }
    try:
        built = preview_svc.build_share_preview(agent, "", "", True, show_all=True)
    except Exception:
        logger.warning("agent reach: resolution failed for %s", agent_id, exc_info=True)
        return out

    items = list(built.get("items") or [])
    visible = _visibility(items, str(caller_id), sees_all=is_owner or caller_is_admin)
    open_areas = set(built.get("everything_areas") or [])
    unresolved = set(built.get("unresolved_areas") or [])

    for area in preview_svc._AREA_ORDER:
        mine = [i for i in items if i["area"] == area]
        shown = [i for i in mine if visible(i)]
        hidden = [i["type"] for i in mine if not visible(i)]
        open_ended = area in open_areas
        if area in unresolved:
            # Could not be worked out: say nothing about it rather than guess.
            logger.warning("agent reach: area %s unresolved for %s", area, agent_id)
            out["areas"].append(
                {"area": area, "open_ended": open_ended, "items": [], "hidden_count": 0, "hidden_label": None}
            )
            continue
        if not mine and not open_ended:
            continue
        if open_ended:
            shown = shown[: preview_svc.EVERYTHING_CAP]
        out["areas"].append(
            {
                "area": area,
                "open_ended": open_ended,
                "items": [{"type": i["type"], "name": i["name"]} for i in shown],
                "hidden_count": len(hidden),
                "hidden_label": hidden_label(hidden),
            }
        )

    if not is_owner:
        out["acts_as_owner"] = [
            {"name": i["name"]} for i in items if i["type"] == "connection" and i.get("acts_as_owner") and visible(i)
        ]
        # Counted, never named: connections that run with the owner's login
        # but sit outside what the caller can see.
        out["acts_as_owner_hidden"] = sum(
            1 for i in items if i["type"] == "connection" and i.get("acts_as_owner") and not visible(i)
        )
    return out
