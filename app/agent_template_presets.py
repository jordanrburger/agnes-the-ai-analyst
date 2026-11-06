from __future__ import annotations

import logging
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import exc as sa_exc

from src.repositories import (
    RequiresPostgresBackend,
    agent_schedules_repo,
    mcp_sources_repo,
    use_pg,
)

logger = logging.getLogger(__name__)

_SLUG_CHARS = re.compile(r"[^a-z0-9]+")


def _slugify(text: str) -> str:
    return _SLUG_CHARS.sub("-", str(text or "").strip().lower()).strip("-")


def has_presets(presets: dict[str, Any] | None) -> bool:
    return presets is not None and bool(presets.get("sources") or presets.get("schedules"))


def _catalog_endpoint(slug: str) -> str:
    from src.mcp_catalog import load_catalog, normalize_endpoint

    for entry in load_catalog():
        if entry.get("slug") == slug:
            return normalize_endpoint(entry.get("endpoint"))
    return ""


def resolve_sources(slugs: list[str]) -> tuple[dict[str, dict[str, Any]], list[str]]:
    from src.mcp_catalog import normalize_endpoint
    from src.wallet.access_classify import is_purchased_source

    rows = [s for s in mcp_sources_repo().list_all(enabled_only=True) if not is_purchased_source(s.get("id"))]
    matched: dict[str, dict[str, Any]] = {}
    missing: list[str] = []
    for slug in slugs:
        endpoint = _catalog_endpoint(slug)
        found = None
        for row in rows:
            if row.get("id") == slug or _slugify(row.get("name") or "") == slug:
                found = row
                break
            if endpoint and normalize_endpoint(row.get("url")) == endpoint:
                found = row
                break
        if found is None:
            missing.append(slug)
        else:
            matched[slug] = found
    return matched, missing


def _reachable(owner_user_id: str, source_id: str) -> bool:
    from src.agent_scope_intersection import first_inaccessible_data_item

    return first_inaccessible_data_item(owner_user_id, [("connection", source_id)]) is None


def plan_presets(presets: dict[str, Any], owner_user_id: str) -> dict[str, Any]:
    if not has_presets(presets):
        return {"connections": [], "sign_in_modes": {}, "applied": [], "skipped": []}
    if not use_pg():
        raise RequiresPostgresBackend("agent template presets")
    from app.api.mcp_policy import uses_personal_login

    matched, missing = resolve_sources(list(presets.get("sources") or []))
    mode = presets.get("connection_mode") or ""
    connections: list[str] = []
    sign_in_modes: dict[str, str] = {}
    applied: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = [{"kind": "source", "slug": slug, "reason": "not_registered"} for slug in missing]
    for slug, source in matched.items():
        source_id = source["id"]
        if not _reachable(owner_user_id, source_id):
            skipped.append({"kind": "source", "slug": slug, "source_id": source_id, "reason": "no_access"})
            continue
        connections.append(source_id)
        entry: dict[str, Any] = {"kind": "source", "slug": slug, "source_id": source_id, "name": source.get("name")}
        if mode and mode != "each_person" and uses_personal_login(source):
            sign_in_modes[source_id] = mode
            entry["connection_mode"] = mode
        else:
            entry["connection_mode"] = "shared" if not uses_personal_login(source) else "each_person"
        applied.append(entry)
    return {
        "connections": connections,
        "sign_in_modes": sign_in_modes,
        "applied": applied,
        "skipped": skipped,
    }


def apply_presets(agent_id: str, owner_user_id: str, plan: dict[str, Any], presets: dict[str, Any]) -> dict[str, Any]:
    from src.agent_tasks.when import ScheduleNotConvertible, schedule_to_utc, user_timezone, zone_of
    from src.scheduler import is_valid_schedule

    applied = list(plan.get("applied") or [])
    skipped = list(plan.get("skipped") or [])
    schedules = list(presets.get("schedules") or [])
    if schedules:
        timezone = user_timezone(owner_user_id)
        zone = zone_of(timezone)
        now = datetime.now(UTC)
        repo = agent_schedules_repo()
        for item in schedules:
            entry: dict[str, Any] = {
                "kind": "schedule",
                "name": item["name"],
                "schedule_local": item["schedule_local"],
                "timezone": timezone,
            }
            try:
                schedule = schedule_to_utc(item["schedule_local"], zone, now)
            except ScheduleNotConvertible:
                skipped.append({**entry, "reason": "invalid_schedule"})
                continue
            if not is_valid_schedule(schedule):
                skipped.append({**entry, "reason": "invalid_schedule"})
                continue
            if repo.get_by_name(agent_id, item["name"]) is not None:
                skipped.append({**entry, "reason": "name_taken"})
                continue
            try:
                repo.create(
                    id=str(uuid.uuid4()),
                    agent_id=agent_id,
                    name=item["name"],
                    schedule=schedule,
                    prompt=item["prompt"],
                    enabled=bool(item.get("enabled", True)),
                )
            except sa_exc.IntegrityError:
                skipped.append({**entry, "reason": "name_taken"})
                continue
            applied.append({**entry, "schedule": schedule})
    return {"applied": applied, "skipped": skipped}


def merged_sign_in_modes(plan: dict[str, Any], requested: dict[str, str] | None) -> dict[str, str] | None:
    preset = dict(plan.get("sign_in_modes") or {})
    if not preset:
        return requested
    return {**preset, **(requested or {})}


def merged_connections(plan: dict[str, Any], requested: list[str] | None) -> list[str] | None:
    preset = list(plan.get("connections") or [])
    if not preset:
        return requested
    out = list(requested or [])
    out.extend(c for c in preset if c not in out)
    return out


__all__ = [
    "apply_presets",
    "has_presets",
    "merged_connections",
    "merged_sign_in_modes",
    "plan_presets",
    "resolve_sources",
]
