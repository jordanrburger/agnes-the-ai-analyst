"""What an admin approves when they let a group use an agent.

``GET /api/admin/agents/{id}/share-preview?group_id=`` answers, in the
vocabulary an approver thinks in: which data packages, collections, memory
domains, skills and connections would the group be able to use through this
agent, what is inside them, which of them the group already holds, and which
act with the owner's own login or can change data.

Sharing semantics this projection follows (see ``src/agent_scope_intersection``):
a grantee uses the agent with the OWNER's access intersected with the agent's
scope. Per area (data, skills, connections, memory) the scope is either
``all`` (everything the owner can reach in that area TODAY) or ``selected``
(only what the owner attached). Row policies apply to the caller, and a
connection whose sign-in mode is ``each_person`` uses the caller's own login;
any other mode acts as the owner.

A connection whose sign-in mode is ``owner_only`` cannot be used by anyone
but the owner, so it is left out (and named in ``owner_only_connections``).

Read-only, reached through the repository factories (either app-state
backend). Every sub-read degrades on its own: a failure leaves the fields it
feeds ``None`` (or the area in ``unresolved_areas``) and never fails the call.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from src import mcp_catalog

logger = logging.getLogger(__name__)

#: Where the MCP catalog's logos ship (same directory the admin catalog reads).
_CATALOG_ICON_DIR = Path(__file__).resolve().parents[1] / "web" / "static" / "icons" / "mcp"

#: Rows listed per area when it opens up to everything the owner can reach.
EVERYTHING_CAP = 50
#: Table names sent with a data package, for the row's hover list.
_TABLE_NAMES_SENT = 40
#: Items checked per request when the inventory summarises its waiting requests.
SUMMARY_REQUEST_CAP = 25

Area = Literal["data", "skills", "connections", "memory"]
ItemType = Literal["data_package", "collection", "table", "memory_domain", "skill", "connection"]

_AREA_FOR_TYPE: dict[str, Area] = {
    "data_package": "data",
    "collection": "data",
    "table": "data",
    "skill": "skills",
    "connection": "connections",
    "memory_domain": "memory",
}
# ResourceType value behind each item type (connections are authorized by tool
# grants, not resource grants).
_RESOURCE_TYPE: dict[str, str] = {
    "data_package": "data_package",
    "collection": "collection",
    "table": "table",
    "skill": "marketplace_plugin",
    "memory_domain": "memory_domain",
}
# agent_scope.item_type per item type.
_SCOPE_TYPE: dict[str, str] = {
    "data_package": "data_package",
    "collection": "collection",
    "table": "table",
    "skill": "plugin",
    "memory_domain": "memory_domain",
    "connection": "connection",
}
_MODE_FIELD: dict[Area, str] = {
    "data": "tables_mode",
    "skills": "plugins_mode",
    "connections": "connections_mode",
    "memory": "memory_mode",
}
_AREA_ORDER: list[Area] = ["data", "skills", "connections", "memory"]
_TYPE_ORDER = ["data_package", "collection", "table", "skill", "connection", "memory_domain"]

#: Resource types outside the four areas that pass through with the owner's
#: access, and that an agent tool could plausibly use. Chats, Slack channels,
#: wallets, collection files, memory items and MCP sources are left out: they
#: are not something an agent tool reads on its own.
_OTHER_ACCESS_LABELS: dict[str, str] = {
    "semantic_model": "semantic models",
    "recipe": "recipes",
    "data_app": "data apps",
    "data_app_authoring": "building data apps",
    "artifact": "artifacts",
    "knowledge_digest": "knowledge digests",
    "store_entity": "store items",
    "design_system": "design systems",
    "agent": "other agents",
}


class SharePreviewItem(BaseModel):
    type: ItemType
    area: Area
    id: str
    name: str
    #: "3 tables", "5 tools", or the item's description (full text).
    detail: str | None = None
    #: Data packages only: the table names (at most ``_TABLE_NAMES_SENT``), in no set order.
    tables: list[str] | None = None
    #: Data packages only: how many tables it holds in all.
    table_count: int | None = None
    #: The item's own page, when it has one.
    href: str | None = None
    #: Connections only: the group would act with the OWNER's login rather than their own.
    acts_as_owner: bool | None = None
    #: ``True`` when the item can change data, ``None`` when that is not knowable.
    can_change_data: bool | None = None
    #: Does the requested group already hold a grant on it (for a connection:
    #: a tool grant and visibility of the source)? ``None`` when it cannot be
    #: checked, or when the request is for Everyone.
    group_has: bool | None = None
    #: Connections only: the MCP catalog entry the source's URL matches, so the
    #: SPA can show its logo. ``None`` for a source that is not in the catalog.
    catalog_slug: str | None = None
    #: Whether a logo file ships for ``catalog_slug``.
    has_icon: bool = False


class AreaCounts(BaseModel):
    """How an area splits for the group, over ALL its items (before the display cap)."""

    total: int
    #: The group does not hold it yet.
    new: int
    #: The group already holds it.
    has: int
    #: Cannot be checked (memory grants are not listed per group), or the
    #: request is for Everyone.
    unknown: int


class SharePreview(BaseModel):
    agent_id: str
    group_id: str
    group_name: str
    is_everyone: bool
    items: list[SharePreviewItem]
    #: Areas whose mode is ``all``: their items are what the owner can reach today.
    everything_areas: list[Area]
    #: ``{area: rows left out}`` for an everything area cut at the cap.
    truncated: dict[str, int] = {}
    #: ``{area: {total, new, has, unknown}}`` for every area with items,
    #: computed over everything reached, before the display cap.
    area_counts: dict[str, AreaCounts] = {}
    #: Areas that could not be listed.
    unresolved_areas: list[Area] = []
    #: Other kinds of access the agent carries from its owner ("semantic models").
    other_access: list[str] = []
    #: Connections left out because only the owner can sign in to them.
    owner_only_connections: list[str] = []
    #: ``everyone``, ``all_data``, ``all_connections``, ``acts_as_owner``,
    #: ``can_change_data``, ``new_for_group``, ``draft``, ``owner_deactivated``.
    #: Computed over everything the agent reaches, before the display cap.
    flags: list[str]


class _Lookups:
    """Whole-table name/detail reads, each tolerated to fail on its own."""

    def __init__(self) -> None:
        self.packages: dict[str, dict[str, Any]] = {}
        self.package_tables: dict[str, list[str]] = {}
        self.tables: dict[str, dict[str, Any]] = {}
        self.collections: dict[str, dict[str, Any]] = {}
        self.domains: dict[str, dict[str, Any]] = {}
        self.plugins: dict[str, dict[str, Any]] = {}
        self.store: dict[str, dict[str, Any]] = {}
        self.sources: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _safe(label: str, fn):
        try:
            return fn()
        except Exception:
            logger.warning("share preview: %s read failed", label, exc_info=True)
            return None

    def load(self, types: set[str]) -> None:
        from src.repositories import (
            data_packages_repo,
            file_corpora_repo,
            marketplace_plugins_repo,
            mcp_sources_repo,
            memory_domains_repo,
            table_registry_repo,
        )

        if "data_package" in types:
            rows = self._safe("packages", lambda: data_packages_repo().list(limit=100000)) or []
            self.packages = {str(r["id"]): r for r in rows}
            members = self._safe("package members", lambda: data_packages_repo().list_member_ids_bulk())
            self.package_tables = {k: list(v) for k, v in (members or {}).items()}
        if types & {"data_package", "table"}:
            rows = self._safe("tables", lambda: table_registry_repo().list_all()) or []
            self.tables = {str(r["id"]): r for r in rows}
        if "collection" in types:
            rows = self._safe("collections", lambda: file_corpora_repo().list_all()) or []
            self.collections = {str(r["id"]): r for r in rows}
        if "memory_domain" in types:
            rows = self._safe("memory domains", lambda: memory_domains_repo().list(limit=100000)) or []
            self.domains = {str(r["id"]): r for r in rows}
        if "skill" in types:
            rows = self._safe("plugins", lambda: marketplace_plugins_repo().list_all()) or []
            self.plugins = {f"{r.get('marketplace_id')}/{r.get('name')}": r for r in rows}
        if "connection" in types:
            rows = self._safe("connections", lambda: mcp_sources_repo().list_all()) or []
            self.sources = {str(r["id"]): r for r in rows}


def _short(text: Any) -> str | None:
    """The description on one line, whole: the client decides how much to show."""
    return " ".join(str(text or "").split()) or None


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _package_tables(item_id: str, lk: _Lookups) -> tuple[list[str], int] | None:
    """``(names sent, table count)`` of a package; ``None`` when unreadable."""
    table_ids = lk.package_tables.get(item_id)
    if table_ids is None:
        return None
    names = [str((lk.tables.get(t) or {}).get("name") or t) for t in table_ids]
    return names[:_TABLE_NAMES_SENT], len(names)


def _describe(item_type: str, item_id: str, lk: _Lookups) -> tuple[str, str | None, str | None]:
    """``(name, detail, href)`` for one item; falls back to the raw id."""
    if item_type == "data_package":
        row = lk.packages.get(item_id) or {}
        tables = _package_tables(item_id, lk)
        detail = None
        if tables is not None:
            detail = _plural(tables[1], "table", "tables")
        elif item_id in lk.packages:
            detail = "No tables yet"
        slug = row.get("slug")
        return str(row.get("name") or item_id), detail, f"/catalog/p/{slug}" if slug else None
    if item_type == "table":
        row = lk.tables.get(item_id) or {}
        return str(row.get("name") or item_id), _short(row.get("description")), f"/catalog/t/{item_id}"
    if item_type == "collection":
        row = lk.collections.get(item_id) or {}
        return str(row.get("name") or item_id), _short(row.get("description")), None
    if item_type == "memory_domain":
        row = lk.domains.get(item_id) or {}
        slug = row.get("slug")
        return str(row.get("name") or item_id), _short(row.get("description")), f"/memory/d/{slug}" if slug else None
    if item_type == "skill":
        if item_id in lk.store:
            row = lk.store[item_id]
            return str(row.get("name") or item_id), _short(row.get("description")) or "Installed from the store", None
        row = lk.plugins.get(item_id) or {}
        marketplace, _, plugin = item_id.partition("/")
        name = str(row.get("name") or plugin or item_id)
        return name, _short(row.get("description")), f"/marketplace/curated/{marketplace}/{plugin}" if plugin else None
    row = lk.sources.get(item_id) or {}
    return str(row.get("name") or item_id), None, f"/connections/{item_id}"


def _owner_state(owner: dict[str, Any] | None, read_ok: bool) -> str:
    from src.service_accounts import is_system_identity

    if not read_ok:
        return "unknown"
    if owner is None:
        return "missing"
    if is_system_identity(owner):
        return "system"
    return "active" if owner.get("active", True) else "deactivated"


def _grant_audiences(resource_type: str) -> dict[str, set[str]]:
    """``{resource_id: audiences holding a grant}`` in one read per type."""
    from src.grant_scopes import audience_id, carrier_group_id
    from src.repositories import resource_grants_repo

    carrier = carrier_group_id()
    out: dict[str, set[str]] = {}
    for g in resource_grants_repo().list_all(resource_type=resource_type) or []:
        out.setdefault(str(g["resource_id"]), set()).add(audience_id(g, carrier))
    return out


def _store_installs(owner_id: str) -> list[dict[str, Any]]:
    from src.repositories import user_store_installs_repo

    return list(user_store_installs_repo().list_for_user(owner_id) or [])


def _store_in_scope(row: dict[str, Any], scoped: set[str]) -> bool:
    """A Store install is in a selected scope by its entity id or ``store/<name>``."""
    return str(row.get("id")) in scoped or f"store/{row.get('name')}" in scoped


def build_share_preview(agent: dict[str, Any], group_id: str, group_name: str, is_everyone: bool) -> dict[str, Any]:
    """The preview for ``agent`` (a live ``agents`` row) and one audience."""
    from app.api.mcp_passthrough import _may_call, _visible_passthrough_tools
    from app.api.mcp_policy import CallerAuthority, agent_sign_in_modes, uses_personal_login
    from app.auth.access import _user_group_ids
    from connectors.internal.access import is_internal_table
    from src.agent_scope_intersection import identity_ids_for_type, resolve_agent_authority
    from src.grant_scopes import EVERYONE_TARGET_ID
    from src.repositories import agents_repo, tool_registry_repo, users_repo

    agent_id = str(agent["id"])
    owner_id = str(agent.get("owner_user_id") or "")
    modes = {area: ("all" if agent.get(field) == "all" else "selected") for area, field in _MODE_FIELD.items()}
    everything_areas: list[Area] = [a for a in _AREA_ORDER if modes[a] == "all"]
    unresolved: set[Area] = set()

    owner = None
    owner_read_ok = True
    try:
        owner = users_repo().get_by_id(owner_id) if owner_id else None
    except Exception:
        owner_read_ok = False
        logger.warning("share preview: owner read failed", exc_info=True)

    # What the agent's scope names, per item type (selected areas).
    scope_ids: dict[str, list[str]] = {t: [] for t in _SCOPE_TYPE}
    try:
        for row in agents_repo().get_scope(agent_id):
            for item_type, scope_type in _SCOPE_TYPE.items():
                if row.get("item_type") == scope_type:
                    scope_ids[item_type].append(str(row["item_id"]))
    except Exception:
        logger.warning("share preview: scope read failed", exc_info=True)
        unresolved.update(a for a in _AREA_ORDER if modes[a] == "selected")

    # Resolved authority: the owner's reach intersected with the agent's scope.
    authority: dict[str, frozenset[str]] | None
    try:
        authority = resolve_agent_authority(agent_id)
    except Exception:
        logger.warning("share preview: authority resolution failed", exc_info=True)
        authority = None

    def _ids(item_type: str) -> list[str]:
        resource_type = _RESOURCE_TYPE[item_type]
        area = _AREA_FOR_TYPE[item_type]
        if authority is not None:
            return sorted(authority.get(resource_type, frozenset()))
        if modes[area] == "all":
            try:
                return sorted(identity_ids_for_type(owner_id, resource_type))
            except Exception:
                unresolved.add(area)
                return []
        return sorted(scope_ids[item_type])

    resolved: dict[str, list[str]] = {t: _ids(t) for t in _RESOURCE_TYPE}

    # Store installs are personal, so they never show up in the authority.
    store_rows: list[dict[str, Any]] = []
    try:
        installs = _store_installs(owner_id) if owner_id else []
        scoped = set(scope_ids["skill"])
        store_rows = [r for r in installs if modes["skills"] == "all" or _store_in_scope(r, scoped)]
    except Exception:
        logger.warning("share preview: store installs read failed", exc_info=True)
        unresolved.add("skills")
    store_ids = {str(r["id"]) for r in store_rows}
    resolved["skill"] = resolved["skill"] + sorted(store_ids)

    lk = _Lookups()
    lk.store = {str(r["id"]): r for r in store_rows}
    lk.load({t for t, ids in resolved.items() if ids} | {"connection", "data_package"})

    # Tables that are not already inside a listed package, and not internal.
    in_packages = {t for p in resolved["data_package"] for t in lk.package_tables.get(p, [])}
    resolved["table"] = [t for t in resolved["table"] if t not in in_packages and not is_internal_table(t)]

    # Connections: the tools the owner may use through this agent, per source.
    tools_by_source: dict[str, list[dict[str, Any]]] = {}
    mutating_sources: set[str] = set()
    tools_known = True
    try:
        caller = CallerAuthority(user_id=owner_id or None, is_admin=False, agent_id=agent_id, restricted=True)
        owner_groups = list(_user_group_ids(owner_id)) if owner_id else []
        for tool in _visible_passthrough_tools(caller):
            tools_by_source.setdefault(str(tool["source_id"]), []).append(tool)
            if tool.get("mutating") and _may_call(tool, is_admin=False, group_ids=owner_groups):
                mutating_sources.add(str(tool["source_id"]))
    except Exception:
        tools_known = False
        logger.warning("share preview: connection tools read failed", exc_info=True)
        unresolved.add("connections")
    candidates = sorted(tools_by_source) if modes["connections"] == "all" else sorted(scope_ids["connection"])

    sign_in = agent_sign_in_modes(agent_id)  # None when the read failed

    def _personal(source_id: str) -> bool:
        source = lk.sources.get(source_id)
        return source is not None and uses_personal_login(source)

    owner_only: list[str] = []
    resolved["connection"] = []
    for source_id in candidates:
        if sign_in is not None and _personal(source_id) and sign_in.get(source_id) == "owner_only":
            owner_only.append(str((lk.sources.get(source_id) or {}).get("name") or source_id))
        else:
            resolved["connection"].append(source_id)

    # Which of these does the group already hold?
    audiences: dict[str, dict[str, set[str]]] = {}
    group_sources: set[str] | None = None
    source_visibility: dict[str, set[str]] | None = None
    if not is_everyone:
        for item_type, resource_type in _RESOURCE_TYPE.items():
            if item_type in ("memory_domain", "table") or not resolved.get(item_type):
                continue  # memory grants only reveal; table grants are a ceiling, not access
            try:
                audiences[item_type] = _grant_audiences(resource_type)
            except Exception:
                logger.warning("share preview: grant read failed for %s", resource_type, exc_info=True)
        if resolved["connection"]:
            try:
                group_sources = {
                    str(t["source_id"]) for t in tool_registry_repo().list_passthrough_for_groups([group_id])
                }
                source_visibility = _grant_audiences("mcp_source")
            except Exception:
                group_sources = None
                logger.warning("share preview: group tool grants read failed", exc_info=True)

    def _group_has(item_type: str, item_id: str) -> bool | None:
        if is_everyone:
            return None
        if item_type == "connection":
            if group_sources is None or source_visibility is None:
                return None
            who = source_visibility.get(item_id)
            visible = who is None or group_id in who or EVERYONE_TARGET_ID in who  # no grant row: ungated
            return item_id in group_sources and visible
        if item_type == "skill" and item_id in store_ids:
            return None
        held = audiences.get(item_type)
        if held is None:
            return None
        who = held.get(item_id, set())
        return group_id in who or EVERYONE_TARGET_ID in who

    def _acts_as_owner(source_id: str) -> bool | None:
        source = lk.sources.get(source_id)
        if sign_in is None or source is None:
            return None
        return uses_personal_login(source) and sign_in.get(source_id, "each_person") == "owner"

    # Flags look at everything reached, before the display cap.
    all_acts = any(_acts_as_owner(c) for c in resolved["connection"])
    can_change = tools_known and any(c in mutating_sources for c in resolved["connection"])
    new_for_group = any(
        _group_has(t, i) is False for t, ids in resolved.items() for i in ids if t not in ("memory_domain", "table")
    )

    # Cap the open-ended areas, keep the attached ones whole. The split into
    # new / has / unknown is counted first, over everything the area reaches.
    truncated: dict[str, int] = {}
    area_counts: dict[str, dict[str, int]] = {}
    shown: list[tuple[str, str]] = []
    for area in _AREA_ORDER:
        entries = [(t, i) for t in _TYPE_ORDER if _AREA_FOR_TYPE[t] == area for i in resolved.get(t, [])]
        if entries:
            states = [_group_has(t, i) for t, i in entries]
            area_counts[area] = {
                "total": len(entries),
                "new": sum(1 for h in states if h is False),
                "has": sum(1 for h in states if h is True),
                "unknown": sum(1 for h in states if h is None),
            }
        if modes[area] == "all" and len(entries) > EVERYTHING_CAP:
            truncated[area] = len(entries) - EVERYTHING_CAP
            entries = entries[:EVERYTHING_CAP]
        shown.extend(entries)

    items: list[dict[str, Any]] = []
    for item_type, item_id in shown:
        name, detail, href = _describe(item_type, item_id, lk)
        acts: bool | None = None
        change: bool | None = None
        catalog_slug: str | None = None
        table_names: list[str] | None = None
        table_count: int | None = None
        if item_type == "data_package":
            tables = _package_tables(item_id, lk)
            if tables is not None:
                table_names, table_count = tables
        if item_type == "connection":
            match = mcp_catalog.match_catalog_entry((lk.sources.get(item_id) or {}).get("url"))
            catalog_slug = match["slug"] if match else None
            count = len(tools_by_source.get(item_id, []))
            acts = _acts_as_owner(item_id)
            parts = [_plural(count, "tool", "tools") if count else "No tools you can use through it"]
            # An item that acts as the owner carries its own tag; no need to say it twice.
            if acts is False and _personal(item_id):
                parts.append("each person signs in")
            detail = " · ".join(parts)
            change = item_id in mutating_sources if tools_known else None
        items.append(
            {
                "type": item_type,
                "area": _AREA_FOR_TYPE[item_type],
                "id": item_id,
                "name": name,
                "detail": detail,
                "tables": table_names,
                "table_count": table_count,
                "href": href,
                "acts_as_owner": acts,
                "can_change_data": change,
                "group_has": _group_has(item_type, item_id),
                "catalog_slug": catalog_slug,
                "has_icon": bool(catalog_slug) and (_CATALOG_ICON_DIR / f"{catalog_slug}.svg").is_file(),
            }
        )

    other_access: list[str] = []
    if authority is not None:
        # Not listed: the agent's own usage records (internal tables, row-filtered
        # to the agent). Every agent has them, so they never change a decision.
        other_access = [label for rt, label in _OTHER_ACCESS_LABELS.items() if authority.get(rt)]

    state = _owner_state(owner, owner_read_ok)
    flags: list[str] = []
    if is_everyone:
        flags.append("everyone")
    if "data" in everything_areas:
        flags.append("all_data")
    if "connections" in everything_areas:
        flags.append("all_connections")
    if all_acts:
        flags.append("acts_as_owner")
    if can_change:
        flags.append("can_change_data")
    if new_for_group:
        flags.append("new_for_group")
    if (agent.get("status") or "draft") != "ready":
        flags.append("draft")
    if state in ("deactivated", "missing"):
        flags.append("owner_deactivated")

    return {
        "agent_id": agent_id,
        "group_id": group_id,
        "group_name": group_name,
        "is_everyone": is_everyone,
        "items": items,
        "everything_areas": everything_areas,
        "truncated": truncated,
        "area_counts": area_counts,
        "unresolved_areas": [a for a in _AREA_ORDER if a in unresolved],
        "other_access": other_access,
        "owner_only_connections": owner_only,
        "flags": flags,
    }


def summarize_share_preview(preview: dict[str, Any]) -> dict[str, Any]:
    """The few facts the requests list shows per request, read off a built preview:
    ``new_count`` (``None`` when the group says nothing about what it holds),
    ``total_count`` (every item reached, uncapped), ``acts_as_owner`` and
    ``can_change_data``."""
    counts = list(preview.get("area_counts", {}).values())
    new = sum(c["new"] for c in counts)
    checkable = new + sum(c["has"] for c in counts)
    flags = preview.get("flags", [])
    return {
        "new_count": new if checkable > 0 else None,
        "total_count": sum(c["total"] for c in counts),
        "acts_as_owner": "acts_as_owner" in flags,
        "can_change_data": "can_change_data" in flags,
    }
