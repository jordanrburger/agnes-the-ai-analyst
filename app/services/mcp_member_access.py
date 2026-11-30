from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from app.resource_types import ResourceType
from src.mcp_tool_shape import passthrough_name
from src.repositories import RequiresPostgresBackend

logger = logging.getLogger(__name__)

GRANT_SOURCE = "mcp_member_access"
DISCOVERY_TIMEOUT_SECONDS = 20.0


class MemberAccessError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class GrantSync:
    added: int = 0
    updated: int = 0
    removed: int = 0


@dataclass
class Discovery:
    attempted: bool = False
    listed: int = 0
    registered: list[str] = field(default_factory=list)
    error: str | None = None


def _repo() -> Any:
    from src.repositories import mcp_source_member_access_repo

    return mcp_source_member_access_repo()


def require_repo() -> Any:
    return _repo()


def get_member_access(source_id: str) -> dict[str, Any] | None:
    try:
        return _repo().get(source_id)
    except RequiresPostgresBackend:
        return None


def sources_with_member_access() -> set[str]:
    try:
        return _repo().list_source_ids()
    except RequiresPostgresBackend:
        return set()


def member_access_group_ids(source_id: str) -> list[str]:
    from src.repositories import resource_grants_repo

    rows = resource_grants_repo().list_all(resource_type=ResourceType.MCP_SOURCE.value)
    return sorted({r["group_id"] for r in rows if r["resource_id"] == source_id})


def member_access_source_ids_for(user_id: str | None) -> set[str]:
    if not user_id:
        return set()
    enabled = sources_with_member_access()
    if not enabled:
        return set()
    from app.auth.access import _allowed_ids_for_user

    return enabled & set(_allowed_ids_for_user(user_id, ResourceType.MCP_SOURCE.value))


def caller_has_member_access(source_id: str, user_id: str | None) -> bool:
    if not user_id or get_member_access(source_id) is None:
        return False
    from app.auth.access import _allowed_ids_for_user

    return source_id in _allowed_ids_for_user(user_id, ResourceType.MCP_SOURCE.value)


def _require_source(source_id: str) -> dict[str, Any]:
    from src.repositories import mcp_sources_repo
    from src.wallet.access_classify import is_purchased_source

    src = mcp_sources_repo().get(source_id)
    if src is None:
        raise MemberAccessError("mcp_source_not_found", f"MCP source {source_id!r} not found")
    if is_purchased_source(source_id):
        raise MemberAccessError(
            "purchased_access_managed",
            "This MCP source belongs to a Purchased Access and is managed through the wallet.",
        )
    return src


def _named_group(group_id: str) -> str:
    from src.grant_scopes import EVERYONE_TARGET_ID, carrier_group_id

    if group_id.lower() != EVERYONE_TARGET_ID:
        return group_id
    return carrier_group_id() or group_id


def resolve_groups(group_ids: Iterable[str]) -> list[str]:
    from src.repositories import user_groups_repo

    stripped = {(g or "").strip() for g in group_ids} - {""}
    wanted = sorted({_named_group(g) for g in stripped})
    if not wanted:
        raise MemberAccessError("group_ids_required", "Choose at least one group.")
    repo = user_groups_repo()
    missing = [g for g in wanted if not repo.get(g)]
    if missing:
        raise MemberAccessError("user_group_not_found", f"Unknown group id(s): {', '.join(missing)}")
    return wanted


def _replace_source_grants(source_id: str, group_ids: list[str], actor_id: str) -> list[str]:
    from src.repositories import resource_grants_repo

    repo = resource_grants_repo()
    rtype = ResourceType.MCP_SOURCE.value
    current = [r for r in repo.list_all(resource_type=rtype) if r["resource_id"] == source_id]
    previous = sorted({r["group_id"] for r in current})
    for row in current:
        if row["group_id"] not in group_ids:
            repo.delete(row["id"])
    for group_id in group_ids:
        repo.ensure_grant(
            group_id=group_id,
            resource_type=rtype,
            resource_id=source_id,
            assigned_by=actor_id,
            source=GRANT_SOURCE,
        )
    return previous


def sync_tool_grants(
    source_id: str,
    *,
    group_ids: list[str] | None = None,
    allow_writes: bool | None = None,
    dropped_group_ids: Iterable[str] = (),
    tool_ids: Iterable[str] | None = None,
    only_missing: bool = False,
) -> GrantSync:
    from src.repositories import tool_registry_repo
    from src.repositories.tool_registry import PASSTHROUGH

    if group_ids is None or allow_writes is None:
        access = get_member_access(source_id)
        if access is None:
            return GrantSync()
        group_ids = member_access_group_ids(source_id) if group_ids is None else group_ids
        allow_writes = bool(access["allow_writes"]) if allow_writes is None else allow_writes
    dropped = set(dropped_group_ids) - set(group_ids)
    wanted_tools = None if tool_ids is None else set(tool_ids)
    repo = tool_registry_repo()
    result = GrantSync()
    for tool in repo.list_for_source(source_id):
        tool_id = tool["tool_id"]
        if wanted_tools is not None and tool_id not in wanted_tools:
            continue
        if tool.get("mode") != PASSTHROUGH:
            continue
        if dropped:
            held = set(repo.grants_for_tool(tool_id))
            for group_id in dropped & held:
                repo.remove_grant(tool_id, group_id)
                result.removed += 1
        if not tool.get("enabled", True):
            continue
        wanted_mutating = bool(allow_writes and tool.get("mutating"))
        existing = {g["group_id"]: g["allow_mutating"] for g in repo.grant_rows_for_tool(tool_id)}
        for group_id in group_ids:
            if group_id not in existing:
                repo.add_grant(tool_id, group_id, allow_mutating=wanted_mutating)
                result.added += 1
            elif bool(existing[group_id]) != wanted_mutating and (not only_missing or not tool.get("mutating")):
                repo.add_grant(tool_id, group_id, allow_mutating=wanted_mutating)
                result.updated += 1
    return result


def grant_new_tool(source_id: str, tool_id: str) -> GrantSync:
    return sync_tool_grants(source_id, tool_ids=[tool_id], only_missing=True)


def grant_new_group(source_id: str, group_id: str) -> GrantSync:
    access = get_member_access(source_id)
    if access is None:
        return GrantSync()
    return sync_tool_grants(
        source_id, group_ids=[group_id], allow_writes=bool(access["allow_writes"]), only_missing=True
    )


def is_last_group(source_id: str) -> bool:
    return get_member_access(source_id) is not None and len(member_access_group_ids(source_id)) <= 1


def set_member_access(
    source_id: str, *, group_ids: Iterable[str], allow_writes: bool, actor_id: str
) -> tuple[dict[str, Any], GrantSync]:
    _require_source(source_id)
    groups = resolve_groups(group_ids)
    held = get_member_access(source_id)
    writes_unchanged = held is not None and bool(held["allow_writes"]) == bool(allow_writes)
    row = _repo().upsert(source_id, allow_writes=allow_writes, actor_id=actor_id)
    previous = _replace_source_grants(source_id, groups, actor_id)
    sync = sync_tool_grants(
        source_id,
        group_ids=groups,
        allow_writes=allow_writes,
        dropped_group_ids=previous,
        only_missing=writes_unchanged,
    )
    return {**row, "group_ids": groups}, sync


def share_new_source(source_id: str, *, group_ids: list[str] | None, actor_id: str) -> list[str] | None:
    from src.grant_scopes import carrier_group_id
    from src.wallet.access_classify import is_purchased_source

    if is_purchased_source(source_id):
        return None
    if group_ids is None:
        everyone = carrier_group_id()
        if everyone is None:
            return None
        group_ids = [everyone]
    try:
        row, _ = set_member_access(source_id, group_ids=group_ids, allow_writes=False, actor_id=actor_id)
    except RequiresPostgresBackend:
        return None
    return row["group_ids"]


def revoke_group(source_id: str, group_id: str) -> GrantSync:
    if get_member_access(source_id) is None:
        return GrantSync()
    return sync_tool_grants(source_id, group_ids=[], allow_writes=False, dropped_group_ids=[group_id])


def clear_member_access(source_id: str) -> bool:
    _require_source(source_id)
    return bool(_repo().delete(source_id))


def _tool_id(source_id: str, name: str) -> str:
    return f"{source_id}__{name}"


def _free(name: str, taken: set[str]) -> bool:
    from app.api.mcp.foundation_tools import is_reserved_tool_name

    return name not in taken and not is_reserved_tool_name(name)


def _assign_exposed_names(source_name: str, names: list[str], taken: set[str]) -> dict[str, str]:
    assigned: dict[str, str] = {}
    for name in names:
        plain = passthrough_name(name)
        if _free(plain, taken):
            assigned[name] = plain
            taken.add(plain)
    for name in names:
        if name in assigned:
            continue
        prefixed = passthrough_name(source_name, name)
        if _free(prefixed, taken):
            assigned[name] = prefixed
            taken.add(prefixed)
        else:
            logger.warning("mcp member access: no free exposed name for tool %r of source %r; skipped", name, source_name)
    return assigned


def free_passthrough_name(source_name: str, original_name: str) -> str:
    from src.repositories import tool_registry_repo
    from src.repositories.tool_registry import PASSTHROUGH

    taken = {t["exposed_name"] for t in tool_registry_repo().list_by_mode(PASSTHROUGH, enabled_only=False)}
    assigned = _assign_exposed_names(source_name, [original_name], taken).get(original_name)
    if assigned is not None:
        return assigned
    base = passthrough_name(source_name, original_name)
    suffix = 2
    while not _free(f"{base}_{suffix}", taken):
        suffix += 1
    return f"{base}_{suffix}"


def register_discovered_tools(source_id: str, tools: list[dict[str, Any]], *, source_name: str) -> list[str]:
    from src.repositories import tool_registry_repo
    from src.repositories.tool_registry import PASSTHROUGH

    repo = tool_registry_repo()
    known = {t["original_name"] for t in repo.list_for_source(source_id)}
    by_name: dict[str, dict[str, Any]] = {}
    for tool in tools:
        name = (tool.get("name") or "").strip()
        if name and name not in known and name not in by_name and repo.get(_tool_id(source_id, name)) is None:
            by_name[name] = tool
    taken = {t["exposed_name"] for t in repo.list_by_mode(PASSTHROUGH, enabled_only=False)}
    exposed = _assign_exposed_names(source_name, list(by_name), taken)
    registered: list[str] = []
    for name, tool in by_name.items():
        if name not in exposed:
            continue
        tool_id = _tool_id(source_id, name)
        repo.upsert(
            tool_id=tool_id,
            source_id=source_id,
            original_name=name,
            exposed_name=exposed[name],
            mode=PASSTHROUGH,
            input_schema=tool.get("input_schema"),
            description=tool.get("description"),
            mutating=not bool(tool.get("read_only")),
            read_only_hint=tool.get("read_only") if isinstance(tool.get("read_only"), bool) else None,
            enabled=True,
        )
        registered.append(tool_id)
    return registered


async def _dial_allowed(src: dict[str, Any]) -> bool:
    from app.api.admin_mcp import _source_url_verdict

    verdict = await _source_url_verdict(src)
    return verdict is None or bool(verdict.ok)


async def discover_tools(source_id: str, *, caller_user_id: str | None, actor_id: str | None) -> Discovery:
    from connectors.mcp import extractor as mcp_extractor
    from connectors.mcp.client import exc_summary
    from src.audit_helpers import log_safe
    from src.repositories import mcp_sources_repo

    result = Discovery()
    if get_member_access(source_id) is None:
        return result
    src = mcp_sources_repo().get(source_id)
    if src is None or not src.get("enabled", True):
        return result
    per_user = (src.get("scope") or "shared").strip().lower() == "per_user"
    effective_caller = caller_user_id if per_user else None
    result.attempted = True
    try:
        if not await _dial_allowed(src):
            result.error = "source_url_refused"
        else:
            tools = await asyncio.wait_for(
                mcp_extractor.introspect_source_async(src, caller_user_id=effective_caller),
                timeout=DISCOVERY_TIMEOUT_SECONDS,
            )
            result.listed = len(tools)
            if get_member_access(source_id) is None:
                result.error = "member_access_cleared"
            else:
                result.registered = register_discovered_tools(source_id, tools, source_name=src.get("name") or source_id)
                sync_tool_grants(source_id, tool_ids=result.registered, only_missing=True)
    except TimeoutError:
        result.error = "timeout"
    except Exception as exc:  # noqa: BLE001
        logger.warning("mcp member access discovery failed for source=%s: %s", source_id, exc_summary(exc))
        result.error = "discovery_failed"
    log_safe(
        user_id=actor_id,
        action="mcp_source.tools.discovered",
        resource=f"mcp_source:{source_id}",
        params={"listed": result.listed, "registered": len(result.registered), "error": result.error},
    )
    return result


async def discover_after_connect(source_id: str, user_id: str) -> Discovery:
    try:
        return await discover_tools(source_id, caller_user_id=user_id, actor_id=user_id)
    except Exception:  # noqa: BLE001
        logger.exception("mcp member access discovery after connect failed for source=%s", source_id)
        return Discovery(attempted=True, error="discovery_failed")
