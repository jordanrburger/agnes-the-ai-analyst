from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException

from app.instance_config import FEATURE_FLAGS, feature_enabled
from src.repositories import resource_grants_repo, user_stack_subscriptions_repo

logger = logging.getLogger(__name__)

_LIBRARY_TRUST_DEFAULT: bool = next(
    (f.default for f in FEATURE_FLAGS if f.name == "library_show_unverified_trust"),
    True,
)

_LIBRARY_FACET_SEARCH_MAX = 200


def data_apps_nav_enabled() -> bool:
    try:
        return feature_enabled("data_apps", "enabled", env_var="AGNES_DATA_APPS_ENABLED", default=False)
    except Exception:
        return False


def show_unverified_trust() -> bool:
    return feature_enabled(
        "library",
        "show_unverified_trust",
        env_var="AGNES_LIBRARY_SHOW_UNVERIFIED_TRUST",
        default=_LIBRARY_TRUST_DEFAULT,
    )


def facts_repo_if_available() -> Any | None:
    from app.instance_config import graph_enabled

    if not graph_enabled():
        return None
    try:
        from src.repositories import graph_repo

        return graph_repo()
    except Exception:
        return None


_ENTITY_FACET_LABELS = {
    "client": ("client", "Client"),
    "industry": ("industry", "Industry"),
    "service_offering": ("offering", "Offering"),
    "doc_type": ("doctype", "Document type"),
}


def _entity_facet_spec() -> list[tuple[str, str, str]]:
    from app.api.graph import configured_facet_types, ontology_facet_types

    out: list[tuple[str, str, str]] = []
    for fact_type in configured_facet_types() or ontology_facet_types():
        mapped = _ENTITY_FACET_LABELS.get(fact_type)
        if mapped:
            out.append((fact_type, mapped[0], mapped[1]))
    return out


def _has_connected_tools(user) -> bool:
    uid = user.get("id") if isinstance(user, dict) else None
    if not uid:
        return False
    try:
        from src.repositories import user_journey_repo

        if (user_journey_repo().get(uid) or {}).get("use_anywhere"):
            return True
    except Exception as e:
        logger.warning("/library: could not read journey state: %s", e)
    try:
        from app.auth.pat_resolver import pat_is_expired
        from src.repositories import access_token_repo

        return any(not pat_is_expired(row) for row in access_token_repo().list_for_user(uid, include_revoked=False))
    except Exception as e:
        logger.warning("/library: could not read access tokens: %s", e)
        return False


_LIBRARY_FOLDER_PEEK = 10


_LIBRARY_MATCH_LIMIT = 25


def _library_child_row_context(col: dict, uid: str) -> dict:
    from app.resource_types import ResourceType

    owned = col.get("created_by") == uid
    try:
        shared_ids = set(resource_grants_repo().list_resource_ids_for_user(uid, ResourceType.COLLECTION.value))
    except Exception:
        shared_ids = set()
    ownership = "mine" if owned and col["id"] not in shared_ids else ("shared_by_me" if owned else "shared_with_me")
    owner_label = "You"
    if not owned:
        try:
            from app.api.store import _resolve_owner_display

            owner_label = _resolve_owner_display(col.get("created_by")) or "Someone"
        except Exception:
            owner_label = "Someone"
    try:
        in_stack = col["id"] in set(user_stack_subscriptions_repo().list_for_user(uid, ResourceType.COLLECTION.value))
    except Exception:
        in_stack = False
    from src.grant_scopes import EVERYONE_TARGET_ID, carrier_group_id, reaches_everyone

    file_groups: dict[str, set] = {}
    try:
        carrier = carrier_group_id()
        for g in resource_grants_repo().list_all(resource_type=ResourceType.CORPUS_FILE.value):
            key = EVERYONE_TARGET_ID if reaches_everyone(g, carrier) else g["group_id"]
            file_groups.setdefault(g["resource_id"], set()).add(key)
    except Exception:
        file_groups = {}

    def visibility(file_id: str) -> str:
        groups = file_groups.get(file_id)
        if not groups:
            return "private"
        if EVERYONE_TARGET_ID in groups:
            return "workspace"
        return "shared"

    return {
        "owned": owned,
        "ownership": ownership,
        "owner_label": owner_label,
        "in_stack": in_stack,
        "visibility": visibility,
    }


DEFAULT_LEDE = (
    "Everything here is what your agents can draw on. Your admin decides "
    "what data you can reach; you choose what your agents can do with it."
)

PAGE_ROW_DEFAULTS: dict = {
    "type_key": "",
    "tab": "",
    "type_label": "",
    "glyph": "",
    "origin": "",
    "origin_label": "",
    "added_iso": None,
    "owner_label": "",
    "ownership": "",
    "visibility": "",
    "visibility_label": "",
    "meta_text": "",
    "shareable": False,
    "share_type": None,
    "requirement": "optional",
    "requirement_label": "",
    "tags": [],
    "marketplace_key": "",
    "marketplace_label": "",
    "marketplace_builtin": False,
    "trust_level": "",
    "verified": False,
    "publisher_kind": "",
    "usage": None,
    "usage_text": "",
    "stack_state": "",
    "stack_pill": "",
    "stack_action": "",
    "stack_undo": "",
    "stack_title": "",
    "stack_locked": False,
    "is_folder": False,
    "file_count": 0,
    "children_hidden": 0,
    "slug": "",
    "parent_id": "",
    "file_id": "",
    "file_name": "",
    "file_kind": "",
    "file_format": "",
    "format_keys": [],
    "ingest_label": "",
    "own_description": "",
    "what_it_does": "",
    "try_asking": "",
    "skill_count": None,
    "status_label": "",
    "entity_client": [],
    "entity_industry": [],
    "entity_offering": [],
    "entity_doctype": [],
    "match_terms": "",
}


def project_page_row(row: dict) -> dict:
    out: dict = {}
    for key, default in PAGE_ROW_DEFAULTS.items():
        value = row.get(key, default)
        if value is None:
            value = default
        out[key] = list(value) if isinstance(value, list) else value
    out["added_iso"] = row.get("added_iso")
    out["share_type"] = row.get("share_type")
    out["usage"] = row.get("usage")
    return out


def add_menu_flags(*, is_admin: bool, destination, data_apps_on: bool, agent_profiles_on: bool) -> dict:
    allowed = None if destination is None else destination.add_menu

    def _in(key: str) -> bool:
        return allowed is None or key in allowed

    return {
        "source": is_admin and _in("source"),
        "tools": is_admin and _in("tools"),
        "package": is_admin and _in("package"),
        "apps": is_admin and data_apps_on and _in("apps"),
        "build": _in("build"),
        "upload": _in("upload"),
        "agent": agent_profiles_on and _in("agent"),
    }


_AGENT_SCOPE_FOR_SECTION: dict[str, tuple[str, str]] = {
    "data_package": ("data_package", "tables_mode"),
    "files": ("collection", "tables_mode"),
    "memory_domain": ("memory_domain", "memory_mode"),
    "mcp_source": ("connection", "connections_mode"),
    "skill": ("plugin", "plugins_mode"),
    "plugin": ("plugin", "plugins_mode"),
}

_PLUGIN_ID_PREFIXES = ("flea-", "curated-")


def _scope_keys(item_type: str, item_id: str) -> list[tuple[str, str]]:
    keys = [(item_type, item_id)]
    if item_type == "plugin":
        keys += [(item_type, item_id[len(p) :]) for p in _PLUGIN_ID_PREFIXES if item_id.startswith(p)]
    return keys


def agents_using(uid: str, *, enabled: bool) -> Callable[[dict], list[dict] | None]:
    from src.repositories import agents_repo

    if not enabled or not uid:
        return lambda row: None
    try:
        repo = agents_repo()
        agents = [a for a in repo.list_for_user(uid) if not a.get("is_default")]
        scope = repo.get_scope_for_agents([a["id"] for a in agents]) if agents else {}
    except Exception as e:
        logger.warning("/library: could not read which agents use each item: %s", e)
        return lambda row: None
    holders: dict[tuple[str, str], set[str]] = {}
    for agent in agents:
        for item in scope.get(agent["id"], []):
            for key in _scope_keys(str(item.get("item_type") or ""), str(item.get("item_id") or "")):
                holders.setdefault(key, set()).add(agent["id"])
    refs = [(a, {"id": str(a["id"]), "name": str(a.get("name") or "")}) for a in agents]

    def used_by(row: dict) -> list[dict] | None:
        if row.get("standalone_collection_id"):
            return None
        spec = _AGENT_SCOPE_FOR_SECTION.get(row.get("type_key") or "")
        if spec is None:
            return None
        item_type, mode_field = spec
        attached = holders.get((item_type, str(row.get("id") or "")), set())
        return [ref for agent, ref in refs if agent["id"] in attached or agent.get(mode_field) == "all"]

    return used_by


@dataclass(frozen=True)
class LibraryPageModel:
    auth: Any
    model: dict
    items: list[dict]
    in_stack_count: int


def load_library_page(user: dict, request, conn, destination) -> LibraryPageModel:
    from app.auth_context import CREDENTIAL_SESSION, build_auth_context
    from app.instance_config import get_knowledge_enabled
    from app.library_model import LibraryQuery, build_library_model
    from app.services.journey import mark_journey

    auth = build_auth_context(user, request=request, conn=conn)
    if auth.credential == CREDENTIAL_SESSION:
        mark_journey(auth.account_id, explored_stack=True)
    narrowed_to = destination.sections if destination is not None else ()
    model = build_library_model(
        auth,
        LibraryQuery(
            sections=narrowed_to,
            with_graph_detail=not narrowed_to or "files" in narrowed_to,
            with_definitions=(destination is None and not get_knowledge_enabled())
            or (destination is not None and destination.show_definitions),
        ),
        conn,
    )
    items = model["library_items"]
    if narrowed_to:
        items = [c for c in items if c.get("type_key") in narrowed_to]
    in_stack_count = (
        model["counts"]["in_stack"]
        if destination is None
        else sum(1 for c in items if c.get("stack_state") == "in_stack")
    )
    return LibraryPageModel(auth=auth, model=model, items=items, in_stack_count=in_stack_count)


def facet_values(facts_repo: Any | None, facet: str, q: str, limit: int, scope: Any) -> dict:
    if facts_repo is None:
        return {"values": []}
    fact_type = {key: fact for fact, key, _label in _entity_facet_spec()}.get(facet)
    if fact_type is None:
        raise HTTPException(status_code=404, detail="unknown_facet")

    readable = scope.accessible_collection_ids
    corpus_ids = list(readable) if readable is not None else None
    limit_norm = max(1, min(limit, _LIBRARY_FACET_SEARCH_MAX))
    try:
        top = facts_repo.facet_top_values_for_collections(
            scope, corpus_ids, types=[fact_type], limit_per_type=limit_norm, q=q
        )
    except Exception as e:
        logger.warning("/library/facets/%s: search failed: %s", facet, e)
        return {"values": []}
    return {
        "values": [
            {"value": v["label"], "label": v["label"], "count": v["document_count"]} for v in top.get(fact_type, [])
        ]
    }
