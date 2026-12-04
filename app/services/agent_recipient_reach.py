from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

from app.services import agent_share_preview as preview_svc
from app.services.per_user_connections import connection_fix_href

logger = logging.getLogger(__name__)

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


REACH_TEMPLATES = {
    "viewer": "sign in as you",
    "open_ended": "anything {owner} can reach",
    "limited": "{owners} access",
    "shared_open_ended": "anything you and {owner} can both reach",
    "shared_limited": "your access, within what {owner} attached",
    "acts_as": "{service} uses {owners} account: anything you change through this agent happens under {owners} account.",
    "owner_not_connected": "{service} isn’t connected on {owners} side, so runs that need it fail.",
}

VIEWER_REACH = REACH_TEMPLATES["viewer"]


def possessive(name: str) -> str:
    return f"{name}’" if name.endswith("s") else f"{name}’s"


def first_name(name: str | None) -> str:
    return (name or "").split(" ")[0] or "its owner"


def _fill(key: str, owner: str, service: str = "") -> str:
    return REACH_TEMPLATES[key].format(owner=owner, owners=possessive(owner), service=service)


def reach_words(access: str, owner: str, open_ended: bool) -> str:
    if access == "viewer":
        return VIEWER_REACH
    return _fill("shared_open_ended" if open_ended else "shared_limited", owner)


def acts_as_words(service: str, owner: str, owner_state: str = "ok") -> str:
    from app.services.admin_agents_inventory import friendly_name

    key = "acts_as" if owner_state == "ok" else "owner_not_connected"
    return _fill(key, owner, friendly_name(service))


def hidden_label(types: list[str]) -> str | None:
    if not types:
        return None
    kinds = set(types)
    if len(kinds) == 1:
        one, many = _NOUN.get(types[0], ("item", "items"))
    else:
        one, many = "item", "items"
    return f"{len(types)} {one if len(types) == 1 else many} you can’t see"


def _readable_memory_domains(caller_id: str, domain_ids: list[str]) -> frozenset[str]:
    from src.repositories import resource_grants_repo

    granted = set(resource_grants_repo().list_resource_ids_for_user(caller_id, "memory_domain"))
    return frozenset(d for d in domain_ids if d in granted)


def _visibility(items: list[dict[str, Any]], caller_id: str, sees_all: bool, surface: str = "all"):
    if sees_all:
        return lambda item: True

    from app.auth.access import _allowed_ids_for_user

    reader = {"id": caller_id, "credential_surface": surface}
    allowed: dict[str, frozenset[str]] = {}
    for item_type, resource_type in _GRANT_TYPE.items():
        if not any(i["type"] == item_type for i in items):
            continue
        try:
            if item_type == "table":
                from src.rbac import get_accessible_tables

                tables = get_accessible_tables(reader)
                allowed[item_type] = frozenset(str(t) for t in (tables or []))
            elif item_type == "memory_domain":
                allowed[item_type] = _readable_memory_domains(
                    caller_id, [i["id"] for i in items if i["type"] == item_type]
                )
            elif item_type == "collection":
                from app.auth.access import accessible_collection_ids

                ids = accessible_collection_ids(reader)
                allowed[item_type] = frozenset(str(i) for i in (ids or []))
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


def _openable_sources(viewer: dict[str, Any] | None) -> frozenset[str]:
    if not viewer:
        return frozenset()
    try:
        from app.api.mcp_passthrough import visible_passthrough_sources

        return frozenset(str(s["id"]) for s in visible_passthrough_sources(viewer))
    except Exception:
        logger.warning("agent reach: openable connections unreadable", exc_info=True)
        return frozenset()


def _connection_states(viewer: dict[str, Any] | None) -> dict[str, str]:
    if not viewer:
        return {}
    try:
        from app.services.per_user_connections import connection_state_by_source

        return connection_state_by_source(viewer)
    except Exception:
        logger.warning("agent reach: connection states unreadable", exc_info=True)
        return {}


_VIEWER_STATE = {"expired": "expired", "sign_in_needed": "not_connected"}
_OWNER_STATE = {"connected": "ok", "expired": "expired"}


def _owner_connection_states(owner_id: str) -> dict[str, str] | None:
    if not owner_id:
        return None
    try:
        from src.repositories import users_repo

        owner = users_repo().get_by_id(owner_id)
    except Exception:
        logger.warning("agent reach: owner unreadable for %s", owner_id, exc_info=True)
        return None
    if not owner:
        return None
    try:
        from app.services.per_user_connections import connection_state_by_source

        return connection_state_by_source(owner)
    except Exception:
        logger.warning("agent reach: owner connection states unreadable for %s", owner_id, exc_info=True)
        return None


def _hidden_by_type(types: list[str]) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    for t in types:
        counts[t] = counts.get(t, 0) + 1
    return [{"type": t, "count": n, "label": hidden_label([t] * n)} for t, n in counts.items()]


_KNOWLEDGE_SCOPE_TYPES = {"data_package", "memory_domain", "collection"}


def _missing_count(agent: dict[str, Any]) -> int:
    from app.api.agents_builder_shared import _classify_knowledge, _decode
    from src.repositories import agents_repo
    from src.request_memo import memoized

    try:
        ids = [str(k) for k in (_decode(agent.get("knowledge"), []) or []) if str(k or "").strip()]
        ids += [
            str(r["item_id"])
            for r in memoized(("agent_scope", str(agent["id"])), lambda: agents_repo().get_scope(str(agent["id"])))
            if r["item_type"] in _KNOWLEDGE_SCOPE_TYPES
        ]
        ids = list(dict.fromkeys(ids))
        return len(ids) - len(_classify_knowledge(ids)) if ids else 0
    except Exception:
        logger.warning("agent reach: attached data unreadable for %s", agent.get("id"), exc_info=True)
        return 0


def build_recipient_reach(
    agent: dict[str, Any],
    *,
    caller_id: str,
    caller_is_admin: bool,
    viewer: dict[str, Any] | None = None,
    caller_surface: str = "all",
) -> dict[str, Any]:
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
        built = preview_svc.build_share_preview(agent, "", "", True, show_all=True, attached_connections=True)
    except Exception:
        logger.warning("agent reach: resolution failed for %s", agent_id, exc_info=True)
        out["unavailable"] = True
        return out

    items = list(built.get("items") or [])
    visible = _visibility(items, str(caller_id), sees_all=is_owner or caller_is_admin, surface=caller_surface)
    openable = (
        visible
        if not is_owner or caller_is_admin
        else _visibility(items, str(caller_id), sees_all=False, surface=caller_surface)
    )
    has_connections = any(i["type"] == "connection" for i in items)
    openable_sources = _openable_sources(viewer) if has_connections else frozenset()
    states = _connection_states(viewer) if has_connections else {}
    owner_states = (
        _owner_connection_states(owner_id)
        if not is_owner and any(i["type"] == "connection" and i.get("acts_as_owner") for i in items)
        else None
    )
    owner_first = first_name(owner_name)

    def _item(i: dict[str, Any]) -> dict[str, Any]:
        out_item: dict[str, Any] = {"type": i["type"], "id": i["id"], "name": i["name"]}
        href = i.get("href")
        if i["type"] == "connection":
            href = href if i["id"] in openable_sources else None
            if i.get("display_name"):
                out_item["display_name"] = i["display_name"]
            if i.get("has_icon") and i.get("catalog_slug"):
                out_item["logo"] = f"/static/icons/mcp/{quote(str(i['catalog_slug']), safe='')}.svg"
            acts = bool(i.get("acts_as_owner")) and not is_owner
            if i.get("deleted") and is_owner:
                out_item["deleted"] = True
                href = None
            elif acts:
                out_item["acts_as_owner"] = True
                if owner_states is not None:
                    owner_state = _OWNER_STATE.get(owner_states.get(i["id"], ""), "not_connected")
                    out_item["owner_state"] = owner_state
                    out_item["acts_as_sentence"] = acts_as_words(i["name"], owner_first, owner_state)
                else:
                    out_item["acts_as_sentence"] = acts_as_words(i["name"], owner_first)
            else:
                state = _VIEWER_STATE.get(states.get(i["id"], ""))
                if state:
                    out_item["state"] = state
                    out_item["fix_href"] = connection_fix_href(str(i["id"]))
        elif not openable(i):
            href = None
        if href:
            out_item["href"] = href
        return out_item

    open_areas = set(built.get("everything_areas") or [])
    unresolved = set(built.get("unresolved_areas") or [])

    def _access(area: str, mine: list[dict[str, Any]], open_ended: bool) -> dict[str, str]:
        if is_owner:
            return {}
        conns = [i for i in mine if i["type"] == "connection"]
        access = "viewer" if area == "connections" and not any(i.get("acts_as_owner") for i in conns) else "owner"
        return {"access": access, "heading": reach_words(access, owner_first, open_ended)}

    for area in preview_svc._AREA_ORDER:
        mine = [i for i in items if i["area"] == area]
        shown = [i for i in mine if visible(i)]
        hidden = [i["type"] for i in mine if not visible(i)]
        open_ended = area in open_areas
        if area in unresolved:
            logger.warning("agent reach: area %s unresolved for %s", area, agent_id)
            out["areas"].append(
                {
                    "area": area,
                    "open_ended": open_ended,
                    **_access(area, mine, open_ended),
                    "items": [],
                    "hidden_count": 0,
                    "hidden_label": None,
                    "unresolved": True,
                }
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
                **_access(area, mine, open_ended),
                "items": [_item(i) for i in shown],
                "hidden_count": len(hidden),
                "hidden_label": hidden_label(hidden),
                "hidden": _hidden_by_type(hidden),
            }
        )

    missing = _missing_count(agent)
    if missing:
        out["missing"] = missing

    if not is_owner:
        out["acts_as_owner"] = [
            {"name": i["name"]} for i in items if i["type"] == "connection" and i.get("acts_as_owner") and visible(i)
        ]
        out["acts_as_owner_hidden"] = sum(
            1 for i in items if i["type"] == "connection" and i.get("acts_as_owner") and not visible(i)
        )
    return out
