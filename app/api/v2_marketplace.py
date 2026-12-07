"""Lightweight v2 marketplace endpoint for MCP and programmatic consumers.

Intentionally minimal: no telemetry, no enrichment, no pagination — just the
skill content a Claude Code agent needs to load skills into its context.

Endpoint:
    GET /api/v2/marketplace/skills

Returns every SKILL.md the caller is RBAC-authorised to read, with the
frontmatter stripped from the body so the plain instruction text lands in
the MCP response. One call, flat list — no follow-up fetches needed.
"""

from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from app.auth.access import _user_group_ids, is_unrestricted_admin, is_user_admin
from app.auth.dependencies import _get_db, get_current_user, non_interactive_credential_kind
from app.auth.session_principal import PRINCIPAL_TYPES
from app.utils import get_marketplaces_dir
from src import marketplace_filter
from src.audit_helpers import identity_for_audit, log_safe
from src.marketplace_filter import (
    _contained_plugin_dir,
    _no_local_dir_reason,
    _resolve_raw,
    escapes_base,
)
from src.marketplace_listing import _parse_frontmatter
from src.repositories import marketplace_plugins_repo, store_entities_repo
from src.store_guardrails._frontmatter import match_frontmatter

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v2/marketplace", tags=["marketplace-v2"])


class SkillEntry(BaseModel):
    marketplace_id: str
    plugin_name: str
    skill_name: str
    name: str
    description: Optional[str] = None
    invocation: Optional[str] = None
    body: str


class SkillsResponse(BaseModel):
    skills: List[SkillEntry]


class SkillReadResponse(SkillEntry):
    content_hash: str
    total_chars: int


class NativeSkillStatus(BaseModel):
    state: Literal["available", "not_added", "disabled", "unpublished", "unsupported"]
    version: str | None = None
    approval_key: str | None = None


@router.get("/native-skill", response_model=NativeSkillStatus)
def native_skill_status(
    request: Request,
    marketplace: str = Query(..., min_length=1, max_length=128),
    plugin: str = Query(..., min_length=1, max_length=128),
    name: str | None = Query(None, min_length=1, max_length=64),
    user: dict = Depends(get_current_user),
):
    """Report a skill version's external distribution status for the signed-in person."""
    from app.api.mcp.native_skill_catalog import (
        native_skill_approvals,
        native_skill_release_for_admin,
        native_skill_release,
    )
    from app.switches import switch_value
    from src.marketplace_filter import STORE_MARKETPLACE_ID

    if not switch_value("mcp_native_skills"):
        return NativeSkillStatus(state="disabled")
    if not name and marketplace == STORE_MARKETPLACE_ID:
        entity = store_entities_repo().get(plugin)
        if entity and entity.get("type") == "skill":
            name = entity.get("synthetic_name")
    if not name:
        return NativeSkillStatus(state="not_added")
    identity = (marketplace, plugin, name)
    installed = native_skill_release(user, identity)
    is_admin = non_interactive_credential_kind(request) is None and is_unrestricted_admin(user)
    release = installed
    if release is None and is_admin:
        release = native_skill_release_for_admin(*identity, admin=user)
    if release is None:
        return NativeSkillStatus(state="unsupported" if is_admin else "not_added")
    approved = release.approval_key in native_skill_approvals()
    return NativeSkillStatus(
        state=("available" if installed else "not_added") if approved else "unpublished",
        version=release.revision[:12],
        approval_key=release.approval_key if is_admin else None,
    )


def _body(text: str) -> str:
    m = match_frontmatter(text)
    return text[m[2] :].lstrip("\n") if m else text


def _skills_for_plugin(
    marketplace_id: str,
    plugin_name: str,
    source: Any = None,
) -> List[SkillEntry]:
    # Third construction of the plugin root in the codebase — and the only one
    # whose output (SKILL.md bodies) goes straight into an HTTP response, so an
    # escape here discloses file contents directly. Shares the containment
    # helper with marketplace_filter's two sites rather than rebuilding the
    # path raw (2026-08-05 audit, F-1). `source` is the catalog entry's
    # declared location — a root-source plugin (`source: "./"`) keeps its
    # skills at the clone root, not under `plugins/<name>/`.
    plugin_root = _contained_plugin_dir(Path(get_marketplaces_dir()), marketplace_id, plugin_name, source=source)
    if plugin_root is None:
        logger.warning(
            "v2 skills: no skills listed for plugin %r in marketplace %r — %s",
            plugin_name,
            marketplace_id,
            _no_local_dir_reason(source),
        )
        return []
    # Curator-supplied content is adversarial and this endpoint puts SKILL.md
    # bytes straight into an HTTP response, so every path on the walk goes
    # through the SAME helper the packagers use — `escapes_base`, which rejects
    # any symlink outright and then checks resolved containment.
    #
    # It replaced two hand-rolled `is_symlink()` calls on `skill_dir` and
    # `skill_md`. Those covered the leaf but not the intermediate: a curator repo
    # shipping `plugins/<name>/skills -> /somewhere/else` still passed
    # `is_dir()`, and every real subdirectory below the link target was then read
    # and returned verbatim. Checking components one at a time is how that gap
    # appeared twice; routing the whole walk through one rule is what closes it
    # (Devin Review on #1183).
    plugin_bases = [plugin_root.resolve()]
    skills_dir = plugin_root / "skills"
    if escapes_base(skills_dir, plugin_bases) or not skills_dir.is_dir():
        return []
    out: List[SkillEntry] = []
    for skill_dir in sorted(skills_dir.iterdir()):
        skill_md = _skill_md(plugin_root, skill_dir.name)
        entry = _read_entry(marketplace_id, plugin_name, skill_dir.name, skill_md) if skill_md else None
        if entry is not None:
            out.append(entry)
    return out


def _skill_md(plugin_root: Path, skill_name: str) -> Path | None:
    plugin_bases = [plugin_root.resolve()]
    skills_dir = plugin_root / "skills"
    if escapes_base(skills_dir, plugin_bases) or not skills_dir.is_dir():
        return None
    skill_dir = skills_dir / skill_name
    if escapes_base(skill_dir, plugin_bases) or not skill_dir.is_dir():
        return None
    skill_md = skill_dir / "SKILL.md"
    if escapes_base(skill_md, plugin_bases) or not skill_md.is_file():
        return None
    return skill_md


def _read_entry(marketplace_id: str, plugin_name: str, skill_name: str, skill_md: Path) -> SkillEntry | None:
    try:
        text = skill_md.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    fm = _parse_frontmatter(text)
    return SkillEntry(
        marketplace_id=marketplace_id,
        plugin_name=plugin_name,
        skill_name=skill_name,
        name=fm.get("name") or skill_name,
        description=fm.get("description"),
        invocation=fm.get("invocation"),
        body=_body(text),
    )


def _accessible_plugins(user: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Return all marketplace_plugins rows the caller can access.

    Backend-aware throughout: the plugin read goes through
    ``marketplace_plugins_repo()`` and the RBAC checks call ``is_user_admin`` /
    ``_user_group_ids`` WITHOUT a connection, so they fall back to the factory.
    Passing a raw DuckDB conn here read an empty plugin set + wrong-backend
    group membership on a Postgres instance.
    """
    if is_user_admin(user["id"]):
        # Admin bypasses RBAC, but admin-disabled plugins are off for everyone —
        # their skills must not be served into Claude's context. The non-admin
        # path below already filters them via list_with_filters' admin_disabled
        # clause.
        return [
            p for p in marketplace_plugins_repo().list_all() if not marketplace_filter.plugin_hidden_on_this_instance(p)
        ]
    group_ids = _user_group_ids(user["id"]) or set()
    items, _ = marketplace_plugins_repo().list_with_filters(
        group_ids=group_ids,
        limit=10_000,
        exclude_ids=marketplace_filter.switched_off_plugin_ids(),
    )
    return items


def _principal_plugins(conn: duckdb.DuckDBPyConnection, principal: Any) -> List[Dict[str, Any]]:
    return [
        {"marketplace_id": entry["marketplace_id"], "name": entry["original_name"], "raw": entry.get("raw")}
        for entry in marketplace_filter.resolve_user_marketplace(conn, principal)
        if entry.get("source") == "marketplace"
    ]


@router.get("/skills", response_model=SkillsResponse)
def list_skills(
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Return all skills from accessible marketplace plugins.

    RBAC-filtered: admins see everything; regular users see only plugins
    their groups have ``resource_grants`` for. Each entry includes the full
    SKILL.md body (frontmatter stripped) so MCP clients can load it directly
    into Claude's context without a follow-up request.
    """
    plugins = _principal_plugins(conn, user) if isinstance(user, PRINCIPAL_TYPES) else _accessible_plugins(user)
    skills: List[SkillEntry] = []
    for plugin in plugins:
        source = _resolve_raw(plugin.get("raw")).get("source")
        skills.extend(_skills_for_plugin(plugin["marketplace_id"], plugin["name"], source=source))
    return SkillsResponse(skills=skills)


SKILL_READ_SWITCH = "mcp_skill_read"
_MAX_AMBIGUOUS_CANDIDATES = 20
_SKILL_NOT_FOUND = {"error": "skill_not_found", "message": "No skill with that name is readable for you."}


def _require_skill_read_enabled(user: dict = Depends(get_current_user)) -> None:
    from app.switches import switch_value

    if not switch_value(SKILL_READ_SWITCH):
        raise HTTPException(status_code=404, detail="Not Found")


def _segment(value: str | None, label: str) -> str | None:
    if value is None:
        return None
    if value in ("", ".", "..") or any(ch in value for ch in ("/", "\\", "\x00")):
        raise HTTPException(
            status_code=422,
            detail={"error": "invalid_name", "message": f"{label} must be one non-empty path segment"},
        )
    return value


def _visible_matches(
    plugins: list[dict[str, Any]], name: str, plugin: str | None, marketplace: str | None
) -> dict[tuple[str, str], Path]:
    matches: dict[tuple[str, str], Path] = {}
    for row in plugins:
        marketplace_id, plugin_name = row["marketplace_id"], row["name"]
        if plugin is not None and plugin_name != plugin:
            continue
        if marketplace is not None and marketplace_id != marketplace:
            continue
        if (marketplace_id, plugin_name) in matches:
            continue
        source = _resolve_raw(row.get("raw")).get("source")
        plugin_root = _contained_plugin_dir(Path(get_marketplaces_dir()), marketplace_id, plugin_name, source=source)
        skill_md = _skill_md(plugin_root, name) if plugin_root is not None else None
        if skill_md is not None and os.access(skill_md, os.R_OK):
            matches[(marketplace_id, plugin_name)] = skill_md
    return matches


def _audit_read(user: Any, outcome: str, name: str, plugin: str | None, marketplace: str | None, **extra: Any) -> None:
    requested = {
        "name": name[:200],
        "plugin": (plugin or "")[:200] or None,
        "marketplace": (marketplace or "")[:200] or None,
    }
    log_safe(
        user_id=identity_for_audit(user)[0],
        action="marketplace.skill.read",
        resource=f"{requested['marketplace'] or '*'}/{requested['plugin'] or '*'}/{requested['name']}",
        params={"outcome": outcome, **requested, **extra},
        result="success" if outcome == "read" else "denied",
    )


@router.get("/skill", response_model=SkillReadResponse, dependencies=[Depends(_require_skill_read_enabled)])
def read_skill(
    name: str = Query(..., description="Skill directory name, as `skill_name` in the skills listing."),
    plugin: str | None = Query(None, description="Plugin name; omitted means any plugin."),
    marketplace: str | None = Query(None, description="Marketplace id; omitted means any marketplace."),
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Return one skill's full SKILL.md body (frontmatter stripped) with its sha256 ``content_hash``.

    The skill is resolved by its directory name among the plugins the caller may
    read, with the same access rules as ``GET /api/v2/marketplace/skills``. A
    skill that does not exist or is not readable answers the same 404; a name
    readable in more than one plugin answers 409 ``ambiguous`` with the
    candidates, so the caller can pass ``plugin`` and ``marketplace``. Only
    available while the ``mcp_skill_read`` switch is on.
    """
    name = _segment(name, "name") or ""
    plugin = _segment(plugin, "plugin")
    marketplace = _segment(marketplace, "marketplace")
    plugins = _principal_plugins(conn, user) if isinstance(user, PRINCIPAL_TYPES) else _accessible_plugins(user)
    matches = _visible_matches(plugins, name, plugin, marketplace)
    if not matches:
        _audit_read(user, "not_found", name, plugin, marketplace)
        raise HTTPException(status_code=404, detail=_SKILL_NOT_FOUND)
    if len(matches) > 1:
        keys = sorted(matches)
        _audit_read(user, "ambiguous", name, plugin, marketplace, candidates=len(keys))
        raise HTTPException(
            status_code=409,
            detail={
                "error": "ambiguous",
                "message": "More than one plugin has a skill with that name; pass plugin and marketplace.",
                "candidates": [{"marketplace_id": m, "plugin_name": p} for m, p in keys[:_MAX_AMBIGUOUS_CANDIDATES]],
                "omitted": max(0, len(keys) - _MAX_AMBIGUOUS_CANDIDATES),
            },
        )
    (marketplace_id, plugin_name), skill_md = next(iter(matches.items()))
    entry = _read_entry(marketplace_id, plugin_name, name, skill_md)
    if entry is None:
        _audit_read(user, "not_found", name, plugin_name, marketplace_id)
        raise HTTPException(status_code=404, detail=_SKILL_NOT_FOUND)
    content_hash = hashlib.sha256(entry.body.encode("utf-8")).hexdigest()
    _audit_read(user, "read", name, plugin_name, marketplace_id, content_hash=content_hash, total_chars=len(entry.body))
    return SkillReadResponse(**entry.model_dump(), content_hash=content_hash, total_chars=len(entry.body))
