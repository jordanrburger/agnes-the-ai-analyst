"""Unified admin REST API for user_groups, members, and resource_grants.

Replaces ``app.api.role_management`` and ``app.api.plugin_access`` with a
single namespace under ``/api/admin``:

  - ``GET/POST/DELETE /api/admin/groups``
  - ``GET/POST/DELETE /api/admin/groups/{group_id}/members``
  - ``GET/POST/DELETE /api/admin/grants``
  - ``GET            /api/admin/resource-types``

Every endpoint is gated by ``require_admin``. Audit log entries are written
for every mutation so an admin's group/grant changes are traceable.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any, Literal

import duckdb
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field
from sqlalchemy import exc as sa_exc
from starlette.concurrency import run_in_threadpool

from app.auth.access import is_user_admin, require_admin, require_admin_not_agent_token
from app.auth.dependencies import _get_db, get_current_user
from app.auth.group_names import GROUP_NAME_MAX_LENGTH, find_name_clash, name_clash_message
from app.auth.read_scope import get_management_scope, get_read_scope
from app.auth.super_admin import (
    INTERNAL_DATA_RIGHTS,
    LISTED_MEMBERSHIP_SOURCE,
    SUPER_ADMIN_MEMBERSHIP_SOURCE,
    SuperAdminGroupUnavailable,
    add_super_admin_member,
    group_display_description,
    group_display_name,
    guard_grant_on_owned_item,
    guard_membership_change,
    guard_protected_group,
    guard_right_grant,
    guard_super_admin_change,
    is_listed_account,
    is_protected_group,
    is_reserved_group_name,
    is_super_admin_group,
    is_super_admin_session,
    list_super_admin_members,
    listed_super_admin_accounts,
    listed_super_admin_emails,
    protected_group_ids,
    refuse_full_data_access_on_unchosen_group,
    refuse_protected_right_on_unit_group,
    remove_super_admin_member,
    require_super_admin,
    require_super_admin_not_agent_token,
    super_admin_count,
    super_admin_status,
    with_listed_super_admin_membership,
)
from app.resource_types import ResourceType, list_resource_types
from app.services.library_sharing import (
    approve_pending_for_grant,
    record_agent_share_added,
    record_agent_share_removed,
    release_store_review,
)
from app.services.user_shares import shares_owned_by
from connectors.sharepoint import site_group_map
from src.audit_helpers import log_safe
from src.grant_access_levels import EDIT as EDIT_LEVEL
from src.grant_access_levels import of as level_of
from src.grant_access_levels import parse as parse_access_level
from src.grant_access_levels import validate as validate_access_level
from src.grant_scopes import (
    AUDIENCE_KIND_GROUP,
    EVERYONE_TARGET_ID,
    EVERYONE_TARGET_LABEL,
    carrier_group_id,
    grants_reaching_user,
    takes_everyone_scope,
)
from src.grant_scopes import audience_id as audience_of_grant
from src.grant_scopes import normalize as normalize_scope
from src.grant_sources import ACCESS_PAGE, resolve_source
from src.grant_sources import describe as describe_grant_source
from src.grant_sources import section_for as grant_section
from app import switches
from app.auth.group_sources import group_labels
from app.auth.group_write_policy import confirm_owned_write, guard_group_write, is_google_managed
from app.instance_config import get_instance_brand_short, with_brand
from src import owned_groups
from src.owned_groups import SWITCH as OWNED_GROUPS_SWITCH
from src.plain_text import has_visible_character
from src.repository_errors import RequiresPostgresBackend
from src.repositories import (
    audit_repo,
    corpus_files_repo,
    file_corpora_repo,
    knowledge_digests_repo,
    mcp_sources_repo,
    resource_grants_repo,
    store_entities_repo,
    tool_registry_repo,
    use_pg,
    user_group_members_repo,
    user_groups_repo,
    users_repo,
)
from src.repositories.user_groups import SystemGroupProtected
from src.request_memo import request_memo_scope
from src.directory.unit_groups import definitions as unit_group_definitions
from src.service_accounts import is_person
from src.sharepoint_access.scope import ReadScope
from src.source_anchors import is_anchor_collection

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin", tags=["access"])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _audit(
    conn: duckdb.DuckDBPyConnection,
    actor_id: str,
    action: str,
    resource: str,
    params: dict | None = None,
) -> None:
    try:
        safe = None
        if params:
            safe = {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in params.items()}
        audit_repo().log(user_id=actor_id, action=action, resource=resource, params=safe)
    except Exception:
        # Audit failures must never break the mutation. Logged at WARN.
        logger.warning("audit log failed for %s/%s", action, resource)


def _validate_resource_type(value: str) -> ResourceType:
    try:
        return ResourceType(value)
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=(f"Unknown resource_type {value!r}. Known types: {[rt.value for rt in ResourceType]}"),
        ) from exc


# ---------------------------------------------------------------------------
# Resource types (read-only, from Python enum)
# ---------------------------------------------------------------------------


@router.get("/resource-types", response_model=list[dict])
async def get_resource_types(
    user: dict = Depends(require_admin),
):
    """List the resource types defined in app.resource_types.

    No DB call — these come from the ``ResourceType`` StrEnum. The shape
    is ``[{key, display_name, description, id_format}]`` so the admin UI
    can render the create-grant form's resource_type dropdown plus a
    placeholder hint for the ``resource_id`` input. The Transcript access and
    Audit log access rights are listed only to a super admin.
    """
    viewer_super = is_super_admin_session(user)
    return [item for item in list_resource_types() if viewer_super or item.get("key") not in _RIGHT_TYPES]


# ---------------------------------------------------------------------------
# Bounded resource search — the picker's counterpart to the (capped)
# overview projection above
# ---------------------------------------------------------------------------


def _search_corpus_files(q: str, limit: int, scope: ReadScope) -> list[dict]:
    """``corpus_file`` search: a real query, not a filter over
    ``_corpus_file_blocks()`` — that projection is now capped per
    collection (see its docstring) and would miss most files."""
    from app.resource_types import _file_meta_line, _owner_emails
    from src.repositories import corpus_files_repo, file_corpora_repo

    if scope.managing:
        import dataclasses

        scope = dataclasses.replace(scope, managing=False)
    files = corpus_files_repo().search_across_corpora(q, limit=limit, scope=scope.without_managed_files())
    if not files:
        return []
    corpora_repo = file_corpora_repo()
    cols: dict = {}
    for cid in {f["corpus_id"] for f in files}:
        try:
            cols[cid] = corpora_repo.get(cid)
        except Exception:
            cols[cid] = None
    owners = _owner_emails((c or {}).get("created_by") for c in cols.values())
    out = []
    for f in files:
        col = cols.get(f["corpus_id"]) or {}
        owner = owners.get(col.get("created_by") or "")
        col_name = col.get("name") or col.get("slug") or ""
        out.append(
            {
                "resource_id": f["id"],
                "name": f.get("filename") or f["id"],
                "slug": None,
                "description": _file_meta_line(f),
                "owner_email": owner,
                "block_name": f"{col_name} · {owner}" if owner else col_name,
            }
        )
    return out


@router.get("/access/resources/{resource_type}/search", response_model=list[dict])
async def search_grantable_resources(
    resource_type: str,
    q: str = Query(..., min_length=2, max_length=200),
    limit: int = Query(50, ge=1, le=200),
    user: dict = Depends(require_admin),
    scope: ReadScope = Depends(get_management_scope),
):
    """Bounded, on-demand search over one resource type's grantable items.

    ``/api/admin/access-overview`` intentionally stopped enumerating every
    ``corpus_file`` item — an instance with hundreds of thousands of files
    made that payload tens of megabytes and froze the admin's browser tab
    rendering it (see ``app.resource_types._corpus_file_blocks``). This is
    how the per-file grant picker finds a file the overview no longer
    lists, without reloading a multi-megabyte snapshot.

    Every other resource type's projection is already small (dozens to low
    hundreds of items, admin-curated), so the same endpoint just filters
    its existing ``list_blocks()`` output in Python rather than growing a
    second search path per type.
    """
    rtype = _validate_resource_type(resource_type)
    q_norm = q.strip()
    if len(q_norm) < 2:
        return []

    if rtype == ResourceType.CORPUS_FILE:
        return _search_corpus_files(q_norm, limit, scope)

    from app.resource_types import RESOURCE_TYPES, list_blocks_for

    spec = RESOURCE_TYPES[rtype]
    q_low = q_norm.lower()
    out: list[dict] = []
    for block in list_blocks_for(spec, scope):
        for item in block.get("items", []):
            hay = " ".join(
                str(item.get(k) or "") for k in ("name", "slug", "resource_id", "description", "owner_email")
            ).lower()
            hay += f" {block.get('name') or ''}".lower()
            if q_low not in hay:
                continue
            out.append({**item, "block_name": block.get("name")})
            if len(out) >= limit:
                return out
    return out


# ---------------------------------------------------------------------------
# Access overview — single-shot payload for the group Access tab
# ---------------------------------------------------------------------------


def _mcp_tool_grants() -> dict:
    """``{source_id: {"total": M, "by_group": {group_id: N}}}`` for every MCP source.

    One pass over the tool registry, grouped by source; per tool, the groups
    it is granted to. Both calls exist on both app-state backends. A source
    with no tools reports ``total: 0`` so the row can say so rather than
    print "0 of 0" as if it were a fraction of something.
    """
    tools = tool_registry_repo()
    out: dict[str, dict] = {}
    for t in tools.list_all():
        sid = str(t.get("source_id") or "")
        if not sid:
            continue
        entry = out.setdefault(sid, {"total": 0, "by_group": {}})
        entry["total"] += 1
        for gid in tools.grants_for_tool(t["tool_id"]):
            entry["by_group"][str(gid)] = entry["by_group"].get(str(gid), 0) + 1
    return out


class AccessOverviewGroup(BaseModel):
    id: str
    name: str
    display_name: str
    description: str | None = None
    is_system: bool
    created_by: str | None = None
    origin: Any = None
    is_google_managed: bool
    mapped_email: str | None = None
    created_at: str | None = None
    member_count: int
    grant_count: int
    is_everyone: bool
    super_admin_only: bool = False
    owner_id: str | None = None
    owner: str | None = None
    service_managed: bool = False


class AccessOverviewAudience(BaseModel):
    id: str
    kind: str
    name: str
    reaches_all: bool
    grant_count: int
    member_count: int | None = None
    origin: Any = None


class AccessOverviewGrant(BaseModel):
    id: str
    group_id: str
    resource_type: str
    resource_id: str
    dangling_status: str | None = None
    requirement: str
    assigned_by: str | None = None
    assigned_by_name: str | None = None
    source: str | None = None
    managed_by: Any = None
    section: Any = None
    audience: str | None = None
    scope: str | None = None


class AccessOverviewResource(BaseModel):
    type_key: str
    type_display: str
    type_description: str | None = None
    family: str
    family_display: str
    blocks: list[dict[str, Any]]


class AccessOverviewFamily(BaseModel):
    key: str
    display_name: str
    blurb: str | None = None


class AccessOverviewResponse(BaseModel):
    groups: list[AccessOverviewGroup]
    audiences: list[AccessOverviewAudience]
    grants: list[AccessOverviewGrant]
    resources: list[AccessOverviewResource]
    mcp_tool_grants: dict[str, dict[str, Any]]
    families: list[AccessOverviewFamily]
    account_total: int
    grant_names: dict[str, str] = {}


@router.get("/access-overview", response_model=AccessOverviewResponse)
def access_overview(
    user: dict = Depends(require_admin),
    scope: ReadScope = Depends(get_management_scope),
):
    """One-shot snapshot for the group detail page's Access tab.

    Returns:
      - ``groups``: every user_group with member + grant counts
      - ``grants``: every (group_id, resource_type, resource_id) row
      - ``resources``: per-resource-type hierarchical layout, where each
        type has a list of *blocks* (parent entities, e.g. a marketplace)
        and each block has *items* (concrete grantable resources).

    UI stitches the three pieces into the two-column layout: groups on
    the left, resources tree on the right with per-item checkboxes whose
    state derives from ``grants``.
    """
    from src.db import SYSTEM_EVERYONE_GROUP

    viewer_super = is_super_admin_session(user)
    all_groups = user_groups_repo().list_all()
    hidden_ids = {g["id"] for g in all_groups if _hidden_from_viewer(g, viewer_super)}
    groups_rows = [g for g in all_groups if g["id"] not in hidden_ids]
    locked_ids = frozenset() if viewer_super else protected_group_ids(groups_rows)
    members_repo = user_group_members_repo()
    grants_repo = resource_grants_repo()

    # Resolved once for the whole payload rather than per row.
    try:
        _carrier = carrier_group_id()
    except Exception as e:  # noqa: BLE001 - a missing carrier must not 500 the page
        logger.warning("access-overview: could not resolve the everyone carrier: %s", e)
        _carrier = None

    owner_ids = sorted({g["owner_id"] for g in groups_rows if g.get("owner_id")})
    accounts = users_repo()
    owners = accounts.get_by_ids(owner_ids)
    service_owner_ids = (
        {account["id"] for account in accounts.list_service_accounts()}
        if owner_ids and use_pg() and switches.switch_value(OWNED_GROUPS_SWITCH)
        else set()
    )
    groups = []
    for g in groups_rows:
        groups.append(
            {
                "owner_id": g.get("owner_id"),
                "owner": owners.get(g["owner_id"], g["owner_id"]) if g.get("owner_id") else None,
                "service_managed": g.get("owner_id") in service_owner_ids,
                "id": g["id"],
                "name": g["name"],
                "display_name": _display_name(g),
                "super_admin_only": g["id"] in locked_ids,
                "description": group_display_description(g),
                "is_system": bool(g.get("is_system", False)),
                "created_by": g.get("created_by"),
                # Same origin / google-management surface as `/api/admin/groups`
                # so the group list can render the identical pill +
                # subtitle treatment without a second source of truth.
                "origin": _derive_origin(g),
                "is_google_managed": is_google_managed(g),
                "mapped_email": _mapped_email(g),
                # The workspace on /admin/access is the only group surface
                # now, so the snapshot has to carry what the retired list
                # table showed in its own column — including when the group
                # came into being. Same `str()` projection as the single-group
                # payload below, so both spell a timestamp the same way.
                "created_at": str(g["created_at"]) if g.get("created_at") else None,
                "member_count": _member_count(g, members_repo),
                "grant_count": grants_repo.count_for_group(g["id"]),
                # Who is actually in the group, so the UI can report the reach
                # of a bundle held by SEVERAL groups as a distinct union
                # rather than a sum. Summing double-counts anyone in two of
                # them, and produced reach figures larger than the number of
                # accounts on the instance.
                #
                # `Everyone` is deliberately excluded: it holds every account
                # by construction, so its roster is the largest list on the
                # instance and shipping it here would dominate a payload that
                # is refetched on every mutation. The client reads
                # `is_everyone` + the `account_total` below instead, which is
                # the same answer at O(1).
                "is_everyone": g.get("name") == SYSTEM_EVERYONE_GROUP,
                # No roster. `member_ids` used to ride here so the browser could
                # union reach and match a search against members; both moved to
                # the server (`/groups/reach`, `/groups/member-search`), which
                # is where the memberships are. The payload no longer grows with
                # headcount, and an admin session no longer distributes the org
                # chart to do two lookups. (Audit S2.)
            }
        )

    # ── Grants this page did NOT make and cannot unmake ──────────────────
    # `assigned_by` answers WHO wrote a grant; `source` (migration 0096)
    # answers WHERE it was written, which is a different question whenever a
    # machine writes rows on an admin's behalf.
    #
    # ONE path now. There used to be a second, derived one: a set of
    # `is_system` plugin ids, consulted for rows that predated the column and
    # for every row on a DuckDB instance. Both were only ever needed because
    # a flag on the plugin decided reach without any grant row saying so.
    # 0098 deleted the flag, so a marketplace_plugin grant is a grant, and
    # what it says about itself is the whole answer.
    def _managed_by(source: str | None, resource_type: str | None = None):
        """The surface that owns this grant, when it is not this page."""
        return describe_grant_source(source, resource_type)

    # Sharers by id → display name, once. `library_sharing` records the

    # actor's user id; the admin API records an email. Only the ids need a
    # lookup, and `get_info_by_ids` is the existing dual-backend batch reader.

    _grant_rows = [r for r in grants_repo.list_all() if _grant_shown(r, viewer_super, hidden_ids)]
    _who: dict[str, str] = {}
    _ids = sorted(
        {
            str(x.get("assigned_by"))
            for x in _grant_rows
            if x.get("assigned_by") and "@" not in str(x.get("assigned_by"))
        }
    )
    if _ids:
        try:
            for uid_, info_ in (users_repo().get_info_by_ids(_ids) or {}).items():
                _who[uid_] = (info_ or {}).get("name") or (info_ or {}).get("email") or uid_
        except Exception:  # a users-table read failure must not take the page down
            logger.exception("sharer names unresolved; rows fall back to the raw assigned_by")

    # ── A dangling data-package grant: deleted vs never existed ──────────
    # `_resolve_dangling_grants` (app/web/admin_signals.py) and the group
    # lens's own `danglingGrantsFor` (admin_access.js) both infer "points at
    # nothing" from a grant whose `resource_id` is absent from the live
    # projection -- which cannot tell a SOFT-DELETED package (the undo
    # re-arms the grant) apart from an id that was never a real package at
    # all (no restore will ever touch it). `get(id, include_deleted=True)`
    # answers that on both backends; resolved once per distinct dangling id
    # here rather than per grant row.
    from src.repositories import data_packages_repo as _dp_repo_factory

    _dp_repo = _dp_repo_factory()
    _live_pkg_ids = {p["id"] for p in _dp_repo.list(limit=100_000)}
    _dangling_pkg_ids = {
        r["resource_id"]
        for r in _grant_rows
        if r["resource_type"] == "data_package" and r["resource_id"] not in _live_pkg_ids
    }
    _dp_dangling_status = {
        pid: ("deleted" if _dp_repo.get(pid, include_deleted=True) is not None else "missing")
        for pid in _dangling_pkg_ids
    }

    grants = [
        {
            "id": r["id"],
            "group_id": r["group_id"],
            "resource_type": r["resource_type"],
            "resource_id": r["resource_id"],
            # Only set for a `data_package` grant whose target is absent
            # from the live projection -- `None` on every ordinary grant.
            # "deleted" (soft-deleted; the undo re-arms it) vs "missing"
            # (never a real package id; no restore will ever touch it).
            "dangling_status": (
                _dp_dangling_status.get(r["resource_id"]) if r["resource_type"] == "data_package" else None
            ),
            # The tier belongs in the snapshot: the editor on /admin/access
            # renders an Available/Required pair per grant off this payload,
            # and without the field every grant read back as Available — a
            # grant saved as Required (here, or through the group drawer,
            # or by `agnes admin grant`) showed the wrong half lit until the
            # page was reloaded from a different endpoint. Same default the
            # single-grant response uses.
            "requirement": r.get("requirement") or "available",
            # WHO wrote the grant. Both writers record it — the admin API
            # stores an email, `library_sharing` (an owner sharing from the
            # Library) stores a user id — so the page can say where a row
            # came from instead of presenting every grant as if an admin
            # made it. The two shapes are resolved client-side against the
            # user list; neither is assumed to be the other.
            "assigned_by": r.get("assigned_by"),
            # The sharer, READABLE. The comment above promised client-side
            # resolution against the user list, and the group list never loads
            # that list — so a Library share rendered "shared by <uuid>" on the
            # one page whose job is to say who. Resolved here instead, in one
            # batched read for the whole page (the same reader the collection
            # projection uses for owners). Emails pass through untouched; ids
            # that no longer resolve stay as they are rather than vanishing.
            "assigned_by_name": _who.get(r.get("assigned_by") or "", r.get("assigned_by")),
            # `None` for an ordinary grant — the page renders those exactly as
            # before. Non-null means: another surface owns this, do not offer a
            # control here that will fail.
            # RESOLVED, not raw: on the frozen DuckDB backend there is no
            # `source` column at all, so a row's writer lives in
            # `assigned_by`. Sending the raw value would have the page show
            # "no source" beside a section that says the row is not
            # actionable — two halves of the payload disagreeing about the
            # same grant.
            "source": resolve_source(r.get("source"), r.get("assigned_by")),
            "managed_by": _managed_by(resolve_source(r.get("source"), r.get("assigned_by")), r["resource_type"]),
            # Which of the page's two sections this row belongs in — the
            # effort's ticket 10. Sent rather than re-derived client-side so
            # the rule lives in ONE place (`grant_sources.revocable`) and a
            # future writer picks its own side by declaring that field.
            #
            # The axis is whether the ADMIN CAN ACT on the row, not who wrote
            # it. Nine writers are not the admin; only two produce rows a
            # revoke cannot remove. Grouping by authorship would file seven
            # revocable kinds under "not yours", including the Library shares
            # an admin most often opens this page to check.
            "section": grant_section(resolve_source(r.get("source"), r.get("assigned_by"))),
            # WHO this row reaches, as the page should label it: the
            # `everyone` sentinel, or a group id. Sent because the page must
            # not have to know about the carrier — an everyone-scoped row is
            # stored against the seeded `Everyone` group and would otherwise
            # render as that group's own grant, which is the attribution the
            # scope exists to stop.
            #
            # `reaches_everyone` rather than `scope` alone, so this answers on
            # BOTH backends: the frozen DuckDB ladder has no `scope` column,
            # and there an everyone-grant IS a grant on the carrier. Reading
            # the column alone would leave a DuckDB instance unable to show
            # an Everyone audience at all.
            #
            # Through `src.grant_scopes.audience_id` rather than the test
            # inlined here, because the effective-access reads ask the exact
            # same question and used to answer it differently (#2254).
            "audience": audience_of_grant(r, _carrier),
            # WHO the grant reaches. NULL/absent means the members of
            # `group_id`; 'everyone' means every account, and `group_id` is
            # then a carrier the page must not attribute the grant to.
            "scope": r.get("scope"),
        }
        for r in _grant_rows
    ]

    # A block of SYNTHESIZED rows lived here — one per (group, system
    # plugin) pair, because a plugin flagged `is_system` reached every group
    # without any grant row saying so, and a page built entirely from grants
    # would otherwise have shown a plugin every user has as held by nobody.
    # 0098 removed the need: the flag is one real everyone-scoped grant, in
    # the list like everything else. What the page owes the reader now is
    # rendering `scope` as an audience instead of attributing the row to its
    # carrier group — that is the Access page's own work, not this
    # projection's.

    # ── Audiences: what the page's list is made of ───────────────────────
    #
    # An audience is a group OR "everyone". `groups` above stays exactly as
    # it was for every existing consumer; this is the shape the redesigned
    # list reads, and it is the answer to "how does an admin see and manage
    # what everyone gets".
    #
    # The everyone entry is NOT a group and says so: no member roster, no
    # member count, nothing to administer — its reach is every account by
    # construction. Its grant count comes from the same `reaches_everyone`
    # test as the rows, so the count and the list can never disagree, and it
    # works on the backend with no `scope` column.
    _everyone_grants = [g for g in grants if g["audience"] == EVERYONE_TARGET_ID]
    audiences = [
        {
            "id": EVERYONE_TARGET_ID,
            "kind": "scope",
            "name": EVERYONE_TARGET_LABEL,
            # Every account, and anyone who joins later — which is the whole
            # difference from the group this replaces.
            "reaches_all": True,
            "grant_count": len(_everyone_grants),
        }
    ] + [
        {
            "id": g["id"],
            "kind": "group",
            "name": g["display_name"] or g["name"],
            "reaches_all": False,
            "grant_count": g["grant_count"],
            "member_count": g["member_count"],
            "origin": g["origin"],
        }
        for g in groups
        # The carrier is not offered as an audience of its own: its
        # everyone-scoped rows are the entry above, and its own grants are
        # counted there too, so listing it again would offer the same reach
        # twice under two names. On an instance where it still holds
        # membership-scoped rows of a withheld type they remain reachable
        # through `groups`/`grants`, which are untouched.
        if _carrier is None or g["id"] != _carrier
    ]

    # Per-resource-type hierarchies. Driven by the registry in
    # app.resource_types — adding a new type there is the one place that
    # surfaces here, no extra wiring. Disabled types (none as of v19 — see
    # `is_resource_type_enabled`) are skipped so the admin UI does not render
    # a chip for grants the runtime cannot enforce yet.
    from app.resource_types import RESOURCE_FAMILIES, enabled_resource_types, list_blocks_for

    # `family` rides along per type so the page can group by it without a
    # second copy of the mapping in Jinja or JS — the registry stays the one
    # place a new resource type gets classified.
    # Sorted into family render order, keeping each family's types in
    # registry order. The page renders Knowledge → Capabilities → Surfaces;
    # sending them interleaved (registry order starts on a capability) would
    # make the UI re-derive an order the registry already knows.
    #
    # `offered_on_access=False` types are skipped entirely, which is what
    # takes `table` out of the picker. Observed, not reasoned: the picker
    # listed every registered table among 239 grantable "knowledge" items,
    # and a production group's list showed page after page of table rows
    # inherited from `Everyone`, each labelled "reached through a package" —
    # rows an admin ticked believing they granted data. Ticking one grants
    # no analyst access (`src/rbac.py::can_access_table` never reads a table
    # grant), so the picker was writing rows nothing reads.
    #
    # Only the OFFER goes. `grants` above is untouched, so an existing table
    # row still renders and still revokes — otherwise the rows already
    # written would become invisible AND unremovable, which is worse than
    # the crowding this fixes.
    _family_rank = {fam: i for i, fam in enumerate(RESOURCE_FAMILIES)}
    resources = [
        {
            "type_key": spec.key.value,
            "type_display": spec.display_name,
            "type_description": with_brand(spec.description),
            "family": spec.family.value,
            "family_display": RESOURCE_FAMILIES[spec.family].display_name,
            "blocks": list_blocks_for(spec, scope),
        }
        for spec in sorted(
            (s for s in enabled_resource_types() if s.offered_on_access or (viewer_super and s.key in _RIGHT_TYPES)),
            key=lambda s: _family_rank[s.family],
        )
    ]
    listed_types = {r["type_key"] for r in resources}
    unlisted = {g["resource_type"] for g in grants} - listed_types
    granted = {(g["resource_type"], str(g["resource_id"])) for g in grants if g["resource_type"] in unlisted}
    shown_names = _resource_display_index(unlisted, scope) if granted else {}
    grant_names = {f"{rt}:{rid}": shown_names[(rt, rid)]["name"] for rt, rid in granted if (rt, rid) in shown_names}
    # Section headers travel separately from the types, so a family with
    # nothing granted still renders as an empty section rather than
    # vanishing — "no capabilities yet" and "no such section" are different
    # things to tell an admin.
    families = [
        {
            "key": fam.value,
            "display_name": fspec.display_name,
            "blurb": with_brand(fspec.blurb),
        }
        for fam, fspec in RESOURCE_FAMILIES.items()
    ]

    return {
        "groups": groups,
        "audiences": audiences,
        "grants": grants,
        "resources": resources,
        # An `mcp_source` grant is necessary but not sufficient: it decides
        # whether the group sees the SERVER at all, and is ANDed with the
        # per-tool `tool_grants` maintained on the source's own page. A row
        # that rendered only the source grant implied completeness it cannot
        # deliver — the admin finished the visible step and the tool stayed
        # dark, with the other half of the answer on a page this one never
        # mentioned (audit F6). So the row can now say "3 of 12 tools
        # granted →": per source, how many tools it has and how many are
        # granted to each group. Built once from the registry, both
        # repositories already exist on both backends, and it is empty on an
        # instance with no MCP sources.
        "mcp_tool_grants": _mcp_tool_grants(),
        "families": families,
        "grant_names": grant_names,
        # Everyone's reach, at O(1) — see the `member_ids` note above. Also
        # the ceiling for any reach figure the UI prints: no set of groups
        # can reach more people than there are accounts.
        "account_total": users_repo().count_people(),
    }


# ---------------------------------------------------------------------------
# User groups
# ---------------------------------------------------------------------------


class GroupResponse(BaseModel):
    id: str
    name: str
    description: str | None = None
    is_system: bool = False
    # 'system' | 'custom' | 'google_sync'. ``custom`` = created by an admin
    # via the UI/CLI (no system marker, no google-sync marker on
    # ``created_by``). Mapped Admin/Everyone (system row wired to a
    # Workspace group via AGNES_GROUP_{ADMIN,EVERYONE}_EMAIL) report
    # 'google_sync' here — Workspace is the authoritative source of
    # membership for those rows, so the chip should advertise that, not
    # the seed mechanism. Unmapped Admin/Everyone stay 'system'.
    origin: str = "custom"
    created_at: str | None = None
    created_by: str | None = None
    member_count: int = 0
    grant_count: int = 0
    owner_id: str | None = None
    owner: str | None = None
    # True iff the row is owned by Google sync — admin UI hides edit/delete
    # affordances and the API rejects mutations with 409 google_managed_readonly.
    is_google_managed: bool = False
    # When the row is the seeded Admin / Everyone system group AND the
    # corresponding env-mapping is configured, this is the upstream
    # Workspace group email that funnels members in. The admin UI renders
    # it as a subtitle under the canonical name (`Admin / admins@...`)
    # so operators can see *which* Workspace group is wired to the system
    # row. Null for regular google_sync rows (their email is already in
    # `name`) and for unmapped system rows.
    mapped_email: str | None = None
    display_name: str = ""
    directory_name: str | None = None
    super_admin_only: bool = False
    unit_path: list[str] | None = Field(
        default=None, description="For a unit group, the unit it follows as a path from the top; otherwise null."
    )
    include_below: bool | None = Field(
        default=None, description="For a unit group, whether units below that unit count; otherwise null."
    )


class CreateGroupRequest(BaseModel):
    name: str = Field(min_length=1, max_length=GROUP_NAME_MAX_LENGTH)
    description: str | None = None
    owned: bool = Field(False, description="You own the group: only you change it; other admins must confirm a change.")


class UpdateGroupRequest(BaseModel):
    name: str | None = None
    description: str | None = None


def _derive_origin(g: dict) -> str:
    """Project a 3-value origin tag from existing user_groups columns.

    - ``Admin`` mapped via ``AGNES_GROUP_ADMIN_EMAIL`` → 'google_sync'
      (the seed badge is suppressed when the row is wired to Workspace —
      Workspace is the authoritative source of membership). ``Everyone``
      had the same mapping until 0098; it is now an ordinary synced group.
    - ``is_system=TRUE`` (otherwise)                   → 'system'
    - ``created_by`` starts with 'system:google'       → 'google_sync'
    - other ``system:`` prefixed creator               → 'system'
    - else                                             → 'custom'
      (admin-created via UI/CLI — the value is named after the *origin*,
      not the creator's role, so it doesn't visually clash with the
      seeded `Admin` system row in the chip layer)
    """
    is_system = bool(g.get("is_system"))
    cb = g.get("created_by") or ""
    name = g.get("name") or ""
    if is_system:
        from app.auth.group_sources import google_config
        from src.db import SYSTEM_ADMIN_GROUP

        admin_email = google_config.active().admin_group
        if admin_email and name == SYSTEM_ADMIN_GROUP:
            return "google_sync"
        return "system"
    if cb.startswith("system:google"):
        return "google_sync"
    if cb.startswith("system:"):
        return "system"
    return "custom"


def google_group_display_name(name: str, origin: str) -> str:
    if origin != "google_sync" or not name or name in ("Admin", "Everyone"):
        return name
    from app.auth.group_sources import google_config

    prefix = google_config.active().group_prefix
    full_local = name.split("@", 1)[0]
    local = full_local
    if prefix and local.lower().startswith(prefix):
        local = local[len(prefix) :]
    local = local.lstrip("_- \t")
    if not local:
        local = full_local
    return local[:1].upper() + local[1:]


def _mapped_email(g: dict) -> str | None:
    """The Workspace group email that funnels members into a system row.

    Only returns a value when the row is the seeded ``Admin`` system group
    AND ``AGNES_GROUP_ADMIN_EMAIL`` is configured. Null otherwise — regular
    google_sync rows already carry the email in ``name``, and unmapped
    system rows have nothing to show. ``Everyone`` was the second case
    until 0098, and is now an ordinary synced group whose ``name`` IS the
    email.
    """
    if not g.get("is_system"):
        return None
    from src.db import SYSTEM_ADMIN_GROUP

    if g.get("name") == SYSTEM_ADMIN_GROUP:
        from app.auth.group_sources import google_config

        return google_config.active().admin_group or None
    return None


_RIGHT_TYPES = frozenset(right.value for right in INTERNAL_DATA_RIGHTS)


def _display_name(g: dict) -> str:
    if g.get("is_system"):
        return group_display_name(g)
    return group_labels.display_name(g) or google_group_display_name(g["name"], _derive_origin(g))


def _member_count(g: dict, members_repo) -> int:
    if is_super_admin_group(g):
        return super_admin_count()
    return members_repo.count_members(g["id"])


def _hidden_from_viewer(g: dict, viewer_super: bool) -> bool:
    return not viewer_super and is_super_admin_group(g)


def _grant_shown(grant: dict, viewer_super: bool, hidden_group_ids: set[str]) -> bool:
    if grant.get("group_id") in hidden_group_ids:
        return False
    return viewer_super or grant.get("resource_type") not in _RIGHT_TYPES


def _group_to_response(
    g: dict,
    members_repo,
    grants_repo,
    super_admin_only: bool = False,
    units: dict | None = None,
) -> GroupResponse:
    unit = (units if units is not None else unit_group_definitions()).get(g["id"])
    return GroupResponse(
        id=g["id"],
        name=g["name"],
        description=group_display_description(g),
        is_system=bool(g.get("is_system", False)),
        origin="directory" if unit else _derive_origin(g),
        unit_path=list(unit["unit_path"]) if unit else None,
        include_below=bool(unit["include_below"]) if unit else None,
        created_at=str(g["created_at"]) if g.get("created_at") else None,
        created_by=g.get("created_by"),
        member_count=_member_count(g, members_repo),
        grant_count=grants_repo.count_for_group(g["id"]),
        is_google_managed=is_google_managed(g),
        owner_id=g.get("owner_id"),
        owner=_owner_label(g.get("owner_id")),
        mapped_email=_mapped_email(g),
        display_name=_display_name(g),
        directory_name=group_labels.directory_name(g),
        super_admin_only=super_admin_only,
    )


def _owner_label(owner_id: str | None) -> str | None:
    if not owner_id:
        return None
    return users_repo().get_by_ids([owner_id]).get(owner_id, owner_id)


def _single_group_response(g: dict, user: dict) -> GroupResponse:
    locked = not is_super_admin_session(user) and is_protected_group(g)
    return _group_to_response(g, user_group_members_repo(), resource_grants_repo(), locked)


def _require_owned_groups() -> None:
    if not switches.switch_value(OWNED_GROUPS_SWITCH):
        raise HTTPException(
            status_code=409,
            detail={"code": "owned_groups_disabled", "message": "Owned groups are switched off."},
        )


def _reject_reserved_name(name: str) -> None:
    if is_reserved_group_name(name):
        raise HTTPException(status_code=409, detail=f"The name {name.strip()!r} is reserved for the super admin group")


def _reject_taken_name(name: str, exclude_id: str | None = None) -> None:
    clash = find_name_clash(name, exclude_id)
    if clash:
        raise HTTPException(status_code=409, detail=name_clash_message(name, clash))


@router.get("/groups", response_model=list[GroupResponse])
def list_groups(
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    viewer_super = is_super_admin_session(user, conn)
    groups = [g for g in user_groups_repo().list_all() if not _hidden_from_viewer(g, viewer_super)]
    locked_ids = frozenset() if viewer_super else protected_group_ids(groups)
    members_repo = user_group_members_repo()
    grants_repo = resource_grants_repo()
    units = unit_group_definitions()
    shown = [_group_to_response(g, members_repo, grants_repo, g["id"] in locked_ids, units) for g in groups]
    return sorted(shown, key=lambda g: ((g.display_name or g.name).casefold(), g.name))


@router.get("/groups/reach", response_model=dict)
async def groups_reach(
    ids: str = Query(..., description="Comma-separated group ids; `everyone` means every account"),
    user: dict = Depends(require_admin),
):
    """How many distinct people a set of audiences reaches.

    The Access page prints this number at the moment an admin decides to
    share — "3 groups · 41 people" beside Apply — and it used to compute it
    in the browser by unioning each group's member ids, which meant every
    group's full roster travelled in the overview payload to support one
    arithmetic operation (audit findings E3 and S2). A group whose roster the
    payload did not carry fell back to its own count, double-counting anyone
    in two such groups, and the result was then clamped to the account total
    to hide the overshoot. A figure precise enough to be trusted and not
    always right, on the screen where reach is being decided.

    Computed here instead, where the memberships are. ``everyone`` — the
    scope sentinel, not a group — short-circuits to the people total: it is
    every account a person signs in as, by construction, so no union can
    exceed it and none is needed. Ordinary groups union their distinct member
    ids, counting the same population. The answer is still clamped to that
    total, but as an invariant rather than a patch: no set of audiences
    reaches more people than there are people.

    "People" excludes service accounts and the identities Agnes seeds for
    itself (``src.service_accounts.is_person``, issue #2256) — the same
    definition ``scope='everyone'`` enforces, so the number an admin reads
    beside Apply is the number of colleagues the share will reach.

    ``ids`` is required (422 when absent, from FastAPI, identically on both
    app-state backends). Declared before ``/groups/{group_id}`` so the
    literal segment is not captured as a group id.
    """
    from src.grant_scopes import EVERYONE_TARGET_ID
    from src.service_accounts import is_person

    wanted = [g.strip() for g in ids.split(",") if g.strip()]
    # People, not rows in `users` (issue #2256). `count_all` counts service
    # accounts and the identities Agnes seeds for itself, and an
    # everyone-scoped grant reaches neither — so it was both the wrong
    # short-circuit for the scope and the wrong ceiling for a group's union.
    account_total = users_repo().count_people()
    if EVERYONE_TARGET_ID in wanted:
        return {"count": account_total, "account_total": account_total}
    members_repo = user_group_members_repo()
    seen: set[str] = set()
    for gid in wanted:
        for m in members_repo.list_members_for_group(gid):
            uid = m.get("id") or m.get("user_id")
            # A group MAY hold a service account — that is the only way one
            # acquires any authority at all (#1534) — but this figure is
            # printed as "N people", so counting it here would put a CI token
            # in the headcount an admin reads when deciding how wide a share
            # is. It would also break the clamp below, which is an invariant
            # only while both sides count the same population.
            if uid and is_person(m):
                seen.add(str(uid))
    return {"count": min(len(seen), account_total), "account_total": account_total}


@router.get("/groups/member-search", response_model=dict)
async def groups_member_search(
    q: str = Query(..., min_length=2, description="Email or name fragment, case-insensitive"),
    user: dict = Depends(require_admin),
):
    """Which groups hold a person matching ``q`` — the group list's third question.

    The Access page's search box has always promised people (its placeholder
    says so), and it answered by matching the typed text against every
    group's member roster in the browser — which is why every group's full
    ``member_ids`` travelled in the overview payload (audit S2). The payload
    grew with headcount, every admin session distributed the org chart to do
    one lookup, and the roster was capped at 500 so the answer was quietly
    wrong on a larger instance.

    Answered here instead, where the memberships are: the same case-insensitive
    email-or-name match ``/api/users?search=`` makes, then each match's groups.
    Per group, up to three matched people come back by name so the row can
    say WHO matched ("matched Ada Lovelace, Grace Hopper"), which is the part
    of the answer an admin actually reads. ``matched_people`` is the total so
    the Everyone audience — every live account by construction — can be
    reported as a hit whenever anyone matched at all.

    ``q`` is required and at least two characters, the same floor the page
    applied client-side; a one-letter search matches half the instance and
    says nothing. Declared before ``/groups/{group_id}`` so the literal
    segment is not captured as a group id.
    """
    people = users_repo().search_recent(limit=500, search=q)
    live = [u for u in people if u.get("active", True) is not False]
    memberships = user_group_members_repo().list_groups_with_meta_for_users([str(u["id"]) for u in live])
    per_group: dict[str, list[dict]] = {}
    for u in live:
        label = {"name": u.get("name") or "", "email": u.get("email") or ""}
        for row in memberships[str(u["id"])]:
            bucket = per_group.setdefault(str(row["group_id"]), [])
            if len(bucket) < 3:
                bucket.append(label)
    return {
        "matches": [{"group_id": gid, "people": ppl} for gid, ppl in per_group.items()],
        "matched_people": len(live),
    }


@router.get("/groups/{group_id}", response_model=GroupResponse)
async def get_group(
    group_id: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Single-group payload for one group.

    Fed the retired ``/admin/groups/{id}`` header; still the endpoint the
    group drawer reads back after a create or rename.
    """
    g = user_groups_repo().get(group_id)
    if not g or _hidden_from_viewer(g, is_super_admin_session(user, conn)):
        raise HTTPException(status_code=404, detail="Group not found")
    return _single_group_response(g, user)


@router.post("/groups", response_model=GroupResponse, status_code=201)
async def create_group(
    payload: CreateGroupRequest,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    name = payload.name.strip()
    if not has_visible_character(name):
        raise HTTPException(status_code=400, detail="Group name is required")
    _reject_reserved_name(name)
    repo = user_groups_repo()
    await run_in_threadpool(_reject_taken_name, name)
    if payload.owned:
        _require_owned_groups()
        try:
            created = owned_groups.create(name, payload.description, user["id"], user)
        except owned_groups.GroupNameTaken as exc:
            raise HTTPException(status_code=409, detail=f"Group {name!r} already exists") from exc
        g = repo.get(created["id"])
    else:
        try:
            g = repo.create(
                name=name,
                description=payload.description,
                created_by=user.get("email"),
            )
        except (sa_exc.IntegrityError, duckdb.ConstraintException) as exc:
            raise HTTPException(status_code=409, detail=f"Group {name!r} already exists") from exc
        _audit(
            conn,
            user["id"],
            "user_group.created",
            f"group:{g['id']}",
            {"name": name},
        )
    members_repo = user_group_members_repo()
    grants_repo = resource_grants_repo()
    return _group_to_response(g, members_repo, grants_repo)


@router.patch("/groups/{group_id}", response_model=GroupResponse)
async def update_group(
    group_id: str,
    payload: UpdateGroupRequest,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
    confirmed: bool = Depends(confirm_owned_write),
):
    repo = user_groups_repo()
    g = repo.get(group_id)
    if not g or _hidden_from_viewer(g, is_super_admin_session(user, conn)):
        raise HTTPException(status_code=404, detail="Group not found")
    guard_group_write(g, user, confirmed)
    name = payload.name.strip() if payload.name is not None and payload.name != g["name"] else None
    if name == g["name"]:
        name = None
    if name == "":
        raise HTTPException(status_code=400, detail="Group name is required")
    if g.get("is_system") and name is not None:
        # System groups: block renames (the canonical names "Admin" /
        # "Everyone" are referenced from app.auth.access and the
        # marketplace filter), but description edits are cosmetic and
        # allowed (admins curate them in /admin/access). The repo
        # layer's narrowed guard (src/repositories/user_groups.py) is
        # the second line of defense.
        raise HTTPException(
            status_code=409,
            detail="System groups cannot be renamed",
        )
    updates: dict = {}
    if name is not None:
        guard_protected_group(g, user, conn)
        updates["name"] = name
    if payload.description is not None:
        updates["description"] = payload.description
    if updates:
        # Taken-name check BEFORE the write, so a rename collision reads the
        # same way a create collision does. Both backends enforce this with a
        # UNIQUE constraint, but letting the driver raise gives two different
        # exception types and — on DuckDB — an unhandled 500. The constraint
        # is still the authority; this is the readable path, and the handler
        # below is the backstop for the race between check and write.
        new_name = updates.get("name")
        if new_name:
            if len(new_name) > GROUP_NAME_MAX_LENGTH:
                raise RequestValidationError(
                    [
                        {
                            "type": "string_too_long",
                            "loc": ("body", "name"),
                            "msg": f"String should have at most {GROUP_NAME_MAX_LENGTH} characters",
                            "input": None,
                        }
                    ]
                )
            if not has_visible_character(new_name):
                raise HTTPException(status_code=400, detail="Group name is required")
            _reject_reserved_name(new_name)
            await run_in_threadpool(_reject_taken_name, new_name, group_id)
        try:
            repo.update(group_id, **updates)
        except SystemGroupProtected as err:
            raise HTTPException(
                status_code=409,
                detail="System groups cannot be renamed",
            ) from err
        except duckdb.ConstraintException as exc:
            # A rename of a group that has members or grants cannot be done
            # in place on the DuckDB app-state backend: `user_groups.name`
            # is UNIQUE, so DuckDB rewrites the row as delete+insert, and the
            # delete trips the FKs that `user_group_members.group_id` and
            # `resource_grants.group_id` hold on `user_groups.id` — even when
            # the name is unchanged. There is no in-place path: DuckDB has no
            # deferrable constraints and no ALTER TABLE DROP CONSTRAINT, and
            # dropping the UNIQUE would need a schema step the PG-first
            # ratchet freezes (src/db.py FROZEN_DUCKDB_SCHEMA_VERSION). The
            # only DuckDB-side workaround — delete the child rows, rewrite the
            # parent, re-insert — is not atomic there, and losing a group's
            # memberships to a mid-write crash is not a trade worth making on
            # an authorization table.
            #
            # Postgres renames in place and is unaffected. So this fails
            # clean, names the real constraint, and says what to do.
            logger.warning("group rename rejected by a database constraint: %s", exc)
            raise HTTPException(
                status_code=409,
                detail=(
                    "This group cannot be renamed while it has members or grants, "
                    "because the app-state database is DuckDB. Move the instance to "
                    "Postgres to rename it, or create a new group with the name you "
                    "want. Its description can still be edited here."
                ),
            ) from exc
        except sa_exc.IntegrityError as exc:
            logger.warning("group update rejected by a database constraint: %s", exc)
            raise HTTPException(status_code=409, detail=f"Group {new_name or g['name']!r} already exists") from exc
        _audit(conn, user["id"], "user_group.updated", f"group:{group_id}", updates)
    return _single_group_response(repo.get(group_id), user)


@router.delete("/groups/{group_id}", status_code=204)
async def delete_group(
    group_id: str,
    user: dict = Depends(require_admin_not_agent_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
    confirmed: bool = Depends(confirm_owned_write),
):
    repo = user_groups_repo()
    g = repo.get(group_id)
    if not g:
        raise HTTPException(status_code=404, detail="Group not found")
    guard_membership_change(g, user, conn)
    guard_group_write(g, user, confirmed)
    if g.get("is_system"):
        raise HTTPException(status_code=409, detail="Cannot delete a system group")
    # Cascade members + grants BEFORE the parent row, through the backend
    # factory — NOT raw conn.execute(). The _get_db conn is always DuckDB, so
    # on a Postgres deployment a raw-conn cascade no-ops against an empty DuckDB
    # while repo.delete() hits PG, leaving resource_grants.group_id /
    # user_group_members.group_id still referencing the about-to-be-deleted
    # group → FK violation → 500. Routing the cascade through the same factory
    # as repo.delete() keeps the children and the parent on the active backend.
    # Each repo call autocommits, so by the time the parent DELETE runs the
    # children are already gone and the v14 FK check passes (the same ordering
    # the pre-#430 DuckDB fix relied on — children before parent).
    try:
        agent_grants = resource_grants_repo().list_all(resource_type=ResourceType.AGENT.value, group_id=group_id)
        user_group_members_repo().delete_all_for_group(group_id)
        resource_grants_repo().delete_all_for_group(group_id)
        for grant in agent_grants:
            record_agent_share_removed(grant["resource_id"], group_id, actor_id=user["id"], via="group_deleted")
        from src.agent_flags import close_for_group

        await run_in_threadpool(close_for_group, group_id)
        repo.delete(group_id)
    except SystemGroupProtected as exc:
        raise HTTPException(status_code=409, detail="Cannot delete a system group") from exc
    _audit(
        conn,
        user["id"],
        "user_group.deleted",
        f"group:{group_id}",
        {"name": g["name"]},
    )
    try:
        site_group_map.scrub_group_from_connections(group_id, actor_id=user["id"])
    except Exception:
        logger.exception("could not scrub deleted group %s from SharePoint site-group maps", group_id)


# ---------------------------------------------------------------------------
# Group members
# ---------------------------------------------------------------------------


class MemberResponse(BaseModel):
    user_id: str
    email: str
    name: str | None = None
    active: bool = True
    source: str
    added_at: str | None = None
    added_by: str | None = None


class AddMemberRequest(BaseModel):
    email: str


_SUPER_ADMIN_LISTED = {
    "error": "super_admin_listed",
    "message": (
        "This person is a super admin because their address is listed in access.super_admins in "
        "instance.yaml. Remove the address there; the API cannot."
    ),
}


def _grant_super_admin(target: dict, actor: dict) -> bool:
    if not is_person(target):
        raise HTTPException(
            status_code=409,
            detail={
                "error": "super_admin_must_be_a_person",
                "message": f"A service account or an identity {get_instance_brand_short()} runs as cannot be a super admin.",
            },
        )
    try:
        return add_super_admin_member(target["id"], SUPER_ADMIN_MEMBERSHIP_SOURCE, actor.get("email"))
    except SuperAdminGroupUnavailable as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "super_admin_group_unavailable",
                "message": "A group that is not the system group holds the name Super Admin. Rename it, then try again.",
            },
        ) from exc


def _revoke_super_admin(user_id: str) -> bool:
    if is_listed_account(users_repo().get_by_id(user_id)):
        raise HTTPException(status_code=409, detail=_SUPER_ADMIN_LISTED)
    return remove_super_admin_member(user_id)


def _refuse_unit_group_members(group: dict) -> None:
    if group["id"] in unit_group_definitions():
        raise HTTPException(
            status_code=409,
            detail={
                "error": "unit_group_members_managed",
                "message": "This group follows a unit of the directory, so its members come from the directory. "
                "Change who is in the unit, or re-point the group to another unit.",
            },
        )


def _add_membership(target: dict, group: dict, actor: dict, already: str = "User already a member") -> str:
    _refuse_unit_group_members(group)
    if is_super_admin_group(group):
        if not _grant_super_admin(target, actor):
            raise HTTPException(status_code=409, detail=already)
        return SUPER_ADMIN_MEMBERSHIP_SOURCE
    members = user_group_members_repo()
    if members.has_membership(target["id"], group["id"]):
        raise HTTPException(status_code=409, detail=already)
    members.add_member(user_id=target["id"], group_id=group["id"], source="admin", added_by=actor.get("email"))
    return "admin"


def _remove_membership(user_id: str, group: dict) -> None:
    _refuse_unit_group_members(group)
    if is_super_admin_group(group):
        if not _revoke_super_admin(user_id):
            raise HTTPException(status_code=404, detail="No super admin membership for this user")
        return
    source = None if group.get("owner_id") else "admin"
    if not user_group_members_repo().remove_member(user_id, group["id"], require_source=source):
        raise HTTPException(status_code=404, detail="No admin-managed membership for this user in this group")


@router.get("/groups/{group_id}/members", response_model=list[MemberResponse])
async def list_members(
    group_id: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    g = user_groups_repo().get(group_id)
    if not g or _hidden_from_viewer(g, is_super_admin_session(user, conn)):
        raise HTTPException(status_code=404, detail="Group not found")
    rows = (
        list_super_admin_members()
        if is_super_admin_group(g)
        else user_group_members_repo().list_members_for_group(group_id)
    )
    members = [
        MemberResponse(
            user_id=r["id"],
            email=r["email"],
            name=r.get("name"),
            active=bool(r.get("active", True)),
            source=r["source"],
            added_at=str(r["added_at"]) if r.get("added_at") else None,
            added_by=r.get("added_by"),
        )
        for r in rows
    ]
    if is_super_admin_group(g):
        members.extend(
            MemberResponse(
                user_id=a["id"],
                email=a["email"],
                name=a.get("name"),
                active=bool(a.get("active", True)),
                source=LISTED_MEMBERSHIP_SOURCE,
            )
            for a in listed_super_admin_accounts(frozenset(r["id"] for r in rows))
        )
    return members


@router.post("/groups/{group_id}/members", response_model=MemberResponse, status_code=201)
async def add_member(
    group_id: str,
    payload: AddMemberRequest,
    user: dict = Depends(require_admin_not_agent_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
    confirmed: bool = Depends(confirm_owned_write),
):
    g = user_groups_repo().get(group_id)
    if not g:
        raise HTTPException(status_code=404, detail="Group not found")
    guard_membership_change(g, user, conn)
    guard_group_write(g, user, confirmed)
    # Case-insensitive: an operator typing the address the way a person
    # writes it must reach the account an OAuth claim created.
    target = users_repo().get_by_email_ci((payload.email or "").strip())
    if not target:
        raise HTTPException(status_code=404, detail=f"User {payload.email!r} not found")
    source = _add_membership(target, g, user)
    _audit(
        conn,
        user["id"],
        "user_group.member_added",
        f"group:{group_id}",
        {"user_email": target["email"]},
    )
    return MemberResponse(
        user_id=target["id"],
        email=target["email"],
        name=target.get("name"),
        active=bool(target.get("active", True)),
        source=source,
        added_at=None,
        added_by=user.get("email"),
    )


@router.delete("/groups/{group_id}/members/{user_id}", status_code=204)
async def remove_member(
    group_id: str,
    user_id: str,
    user: dict = Depends(require_admin_not_agent_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
    confirmed: bool = Depends(confirm_owned_write),
):
    # Last-admin guard: refuse to remove anyone from the seeded Admin group
    # when they are the only active admin — recovery from zero admins
    # requires direct DB access. Same protection as delete_user / update_user
    # (active=False) in app/api/users.py.
    group = user_groups_repo().get(group_id)
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")
    guard_membership_change(group, user, conn)
    guard_group_write(group, user, confirmed)
    if group["name"] == "Admin" and is_user_admin(user_id, conn) and users_repo().count_admins(active_only=True) <= 1:
        raise HTTPException(
            status_code=409,
            detail="Cannot remove the last admin — at least one user must remain in the Admin group",
        )
    if group["name"] == "Everyone":
        raise HTTPException(
            status_code=409,
            detail="Everyone is automatic membership — every active account belongs to it and it cannot be removed individually",
        )
    _remove_membership(user_id, group)
    _audit(
        conn,
        user["id"],
        "user_group.member_removed",
        f"group:{group_id}",
        {"user_id": user_id},
    )


# ---------------------------------------------------------------------------
# Resource grants
# ---------------------------------------------------------------------------


class GrantResponse(BaseModel):
    id: str
    group_id: str
    group_name: str
    resource_type: str
    resource_id: str
    assigned_at: str | None = None
    assigned_by: str | None = None
    # v49: 'available' | 'required' — Required tier is in-stack by default
    # for every group member without an explicit subscription.
    requirement: str = "available"
    # WHO the grant reaches: null for the members of `group_id`, 'everyone'
    # for every account. When set, `group_id`/`group_name` name the CARRIER
    # row the scope is stored on and must not be read as the audience.
    scope: str | None = None
    access_level: str = Field(
        default="read",
        description='Collections only: "read" (list, open, search, download) or "edit" (also upload, replace, '
        'move, delete and re-ingest files). Every other resource type is "read".',
    )
    reaches_nobody: bool | None = Field(
        None,
        description="On a memory-domain curation grant just created: true when the domain is shared with no group, "
        "so its curators review knowledge nobody receives yet. Null everywhere else.",
    )


class CreateGrantRequest(BaseModel):
    # The audience, when the audience is a group. An everyone-scoped grant
    # still needs one — the column is NOT NULL — and a caller that does not
    # care which may send the carrier id from `GET /api/admin/groups`; see
    # `src.grant_scopes.carrier_group_id`.
    group_id: str
    resource_type: str
    resource_id: str
    # v49 added the ``requirement`` enum on ``resource_grants``; the POST
    # endpoint must accept it so clients can create a grant at the
    # ``required`` tier in one round-trip. Without this, /admin/access
    # + the inline RBAC matrices (Edit Data Package / Edit Memory Domain
    # / Edit Recipe) silently fell through to the column default
    # (``available``), and a re-open of the same modal showed the
    # admin's "required" pick as "available" — looks like the save
    # silently failed. Default kept at None so callers that don't
    # explicitly pass a value still land at DB's column default.
    requirement: str | None = None
    # ``'everyone'`` makes this grant reach every account rather than the
    # members of ``group_id``. This is the ONE writer of that state — an
    # admin used to reach it by marking a plugin "system" on
    # /admin/marketplaces, which was a second writer of distribution with
    # its own vocabulary, and applied to plugins only. Withheld for the four
    # types where "everyone" is not a coherent audience
    # (``grant_scopes.SCOPE_WITHHELD_TYPES``).
    scope: str | None = None
    access_level: str | None = Field(
        default=None,
        description='Collections only: "read" (the default) or "edit"; "reader" and "editor" are accepted too.',
    )


def _grant_to_response(g: dict) -> GrantResponse:
    return GrantResponse(
        id=g["id"],
        group_id=g["group_id"],
        group_name=group_labels.group_label(g.get("group_name", "")),
        resource_type=g["resource_type"],
        resource_id=g["resource_id"],
        assigned_at=str(g["assigned_at"]) if g.get("assigned_at") else None,
        assigned_by=g.get("assigned_by"),
        requirement=g.get("requirement") or "available",
        scope=g.get("scope"),
        access_level=level_of(g),
        reaches_nobody=g.get("reaches_nobody"),
    )


def _parsed_access_level(resource_type: str, raw: str | None) -> str | None:
    if raw is None:
        return None
    level = parse_access_level(raw)
    try:
        if level is None:
            raise ValueError(raw)
        return validate_access_level(resource_type, level)
    except ValueError:
        raise HTTPException(
            status_code=422,
            detail={"error": "invalid_access_level", "access_level": raw, "resource_type": resource_type},
        ) from None


@router.get("/grants", response_model=list[GrantResponse], dependencies=[Depends(request_memo_scope)])
def list_grants(
    resource_type: str | None = None,
    group_id: str | None = None,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    if resource_type:
        _validate_resource_type(resource_type)
    rows = resource_grants_repo().list_all(
        resource_type=resource_type,
        group_id=group_id,
    )
    return [_grant_to_response(r) for r in rows]


@router.post("/grants/reconcile-everyone-scope")
async def reconcile_everyone_scope(
    dry_run: bool = False,
    user: dict = Depends(require_admin_not_agent_token),
):
    """Finish the ``scope='everyone'`` conversion migration 0098 declined.

    0098's step 3 is guarded in two directions and refuses rather than change
    who can see what: a PERSON outside the seeded ``Everyone`` group would gain
    everything it holds, and a non-person INSIDE it would lose grants it holds
    today (the scope reaches people only, #2256). Both refusals log "a later
    release converts the rows once …" — and nothing implemented that release,
    so an instance that tripped a guard stayed half-converted permanently: new
    writes use the column, the pre-0098 rows stay group-shaped, and the
    revision is stamped and never runs again.

    This is that release, as an operation an admin can re-run after tidying the
    membership the guard named. It applies the SAME two guards (pinned against
    the migration by ``tests/db_pg/test_everyone_scope_reconcile.py``) and
    writes nothing when either fires, so calling it on a still-inconsistent
    instance is safe and merely reports.

    Postgres-only: the frozen DuckDB ladder has no ``scope`` column, so there
    is no half-converted state to close there. The repository raises the typed
    ``RequiresPostgresBackend`` and the app-wide handler renders a ``501``.
    """
    report = resource_grants_repo().reconcile_everyone_scope(dry_run=dry_run)
    # Audited even on a blocked or no-op run: "an admin asked whether the
    # conversion could complete, and the answer was no" is exactly the trail
    # an operator needs while working the membership down.
    # `params=`, NOT `details=`: neither backend's `log()` has ever had a
    # `details` kwarg, and `log_safe` swallows the resulting TypeError by
    # design (a failed audit write must not fail the request it describes) —
    # so the first version of this call returned 200 while writing no audit
    # row at all, on either backend. Pinned by
    # tests/db_pg/test_everyone_scope_reconcile.py::
    # test_a_run_is_actually_written_to_the_audit_log, which reads the row
    # back instead of trusting the status code.
    log_safe(
        user_id=user.get("id"),
        action="resource_grant.everyone_scope_reconciled",
        result=report["status"],
        params={
            "status": report["status"],
            "converted": report["converted"],
            "would_convert": report["would_convert"],
            "blocked_by": report["blocked_by"],
            "people_outside_group": report["people_outside_group"],
            "non_people_inside_group": report["non_people_inside_group"],
            "dry_run": report["dry_run"],
        },
    )
    return report


def _refuse_purchased_grant(grant: dict, user: dict, surface: str) -> None:
    if grant.get("resource_type") != "mcp_source":
        return
    from app.api.mcp_policy import refuse_purchased_access_source

    refuse_purchased_access_source(grant.get("resource_id"), user_id=user.get("id"), surface=surface)


_RESOURCE_FOREIGN_KEYS = {
    f"fk_resource_grants_{resource_type}": resource_type
    for resource_type in ("table", "data_package", "memory_domain", "memory_item", "recipe")
}


def _missing_resource_type(exc: Exception) -> str | None:
    orig = getattr(exc, "orig", None)
    if getattr(orig, "sqlstate", None) != "23503":
        return None
    return _RESOURCE_FOREIGN_KEYS.get(getattr(getattr(orig, "diag", None), "constraint_name", None) or "")


_RESOURCE_NOT_FOUND_MESSAGES = {
    "marketplace_plugin": (
        "{resource_id!r} is not a plugin of a registered marketplace. resource_id takes "
        "'<marketplace>/<plugin>' with a registered marketplace and a valid plugin name; "
        "the plugin itself may arrive with the marketplace's next sync."
    ),
    "data_app": "No data app has the slug {resource_id!r}.",
    "slack_channel": (
        "{resource_id!r} is not a Slack channel id. "
        "resource_id takes the channel id (it starts with C or G), not the channel's name."
    ),
}


def _resource_not_found(resource_type: str, resource_id: str) -> HTTPException:
    template = _RESOURCE_NOT_FOUND_MESSAGES.get(resource_type)
    if template is not None:
        message = template.format(resource_id=resource_id)
    else:
        message = (
            f"No {resource_type} has the id {resource_id!r}. "
            f"resource_id takes the {resource_type}'s id, not its slug or name."
        )
    return HTTPException(status_code=404, detail={"error": "resource_not_found", "message": message})


def _live_agent(resource_id: str) -> dict | None:
    from src.repositories import agents_repo

    row = agents_repo().get_by_id(resource_id, include_managed=True)
    return row if row and not row.get("deleted_at") else None


def _grantable_corpus_file(resource_id: str) -> dict | None:
    from src.ingest.document_source_access import reserved_connection_id

    row = corpus_files_repo().get(resource_id)
    if row is None:
        return None
    corpus_id = str(row.get("corpus_id"))
    if is_anchor_collection(corpus_id) or reserved_connection_id(corpus_id) is not None:
        return None
    return row


def _registered_marketplace(resource_id: str) -> dict | None:
    from src.marketplace import is_safe_plugin_name
    from src.repositories import marketplace_registry_repo

    marketplace, _, plugin = resource_id.partition("/")
    if not marketplace or not is_safe_plugin_name(plugin):
        return None
    return marketplace_registry_repo().get(marketplace)


def _data_app_by_slug(resource_id: str) -> dict | None:
    from src.repositories import data_apps_repo

    return data_apps_repo().get_by_slug(resource_id, include_trashed=True)


def _slack_channel_id(resource_id: str) -> str | None:
    from src.data_apps.alerts import SLACK_CHANNEL_ID

    return resource_id if SLACK_CHANNEL_ID.fullmatch(resource_id) else None


_RESOURCE_LOOKUPS: dict[ResourceType, Callable[[str], Any]] = {
    ResourceType.MARKETPLACE_PLUGIN: _registered_marketplace,
    ResourceType.DATA_APP: _data_app_by_slug,
    ResourceType.SLACK_CHANNEL: _slack_channel_id,
    ResourceType.AGENT: _live_agent,
    ResourceType.COLLECTION: lambda resource_id: file_corpora_repo().get(resource_id),
    ResourceType.CORPUS_FILE: _grantable_corpus_file,
    ResourceType.STORE_ENTITY: lambda resource_id: store_entities_repo().get(resource_id),
    ResourceType.MCP_SOURCE: lambda resource_id: mcp_sources_repo().get(resource_id),
    ResourceType.KNOWLEDGE_DIGEST: lambda resource_id: knowledge_digests_repo().get(resource_id),
}


def _refuse_missing_resource(rt: ResourceType, resource_id: str) -> None:
    lookup = _RESOURCE_LOOKUPS.get(rt)
    if lookup is not None:
        missing = lookup(resource_id) is None
    else:
        missing = bool(resource_grants_repo().missing_resource_ids(rt.value, [resource_id]))
    if missing:
        raise _resource_not_found(rt.value, resource_id)


def _check_create_grant(payload: CreateGrantRequest, user: dict) -> tuple[ResourceType, str | None]:
    rt = _validate_resource_type(payload.resource_type)
    guard_right_grant(rt.value, user)
    if payload.resource_id:
        guard_grant_on_owned_item(rt.value, payload.resource_id, user)
    if rt.value in _RIGHT_TYPES and payload.resource_id != rt.value:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "right_resource_id",
                "message": f"The {rt.value} right is granted on itself: send resource_id {rt.value!r}.",
            },
        )
    if rt.value == "artifact":
        # Artifact sharing has ONE writer, the sharing API: it takes the
        # artifact's reach lock, checks the live-data audience and bumps
        # `share_generation` so data tokens minted under the old reach die.
        # A grant minted here did none of that (formal/artifact_sharing,
        # PR #2969 decision 3). Existing rows keep working and stay
        # listable/deletable here.
        raise HTTPException(
            status_code=422,
            detail={
                "error": "use_artifact_sharing",
                "message": (
                    "Artifacts are shared through the sharing API, not the generic grant API: "
                    "PUT /api/sharing/artifact/{id} or `agnes artifact share ARTIFACT --group G --level reader`."
                ),
            },
        )
    if rt == ResourceType.DATA_APP and payload.resource_id:
        from src.data_apps.identity import service_account_of
        from src.repositories import data_apps_repo

        app_row = data_apps_repo().get_by_slug(payload.resource_id, include_trashed=True)
        if app_row is not None and service_account_of(app_row) is not None:
            raise HTTPException(
                status_code=422,
                detail={
                    "error": "use_service_app_sharing",
                    "message": (
                        "This app runs as a service account, so it is shared through the sharing API, which "
                        "asks you to confirm that everyone in the group will see what the account may see: "
                        "PUT /api/sharing/data_app/{slug} with confirm_broad_share, or "
                        "`agnes app share SLUG --group G --confirm-broad-share`."
                    ),
                },
            )
    if rt == ResourceType.AGENT:
        from app.services.library_sharing import agent_is_ready
        from src.repositories import agents_repo

        agent_row = agents_repo().get_by_id(payload.resource_id)
        if agent_row and not agent_row.get("deleted_at") and not agent_is_ready(payload.resource_id):
            raise HTTPException(
                status_code=409,
                detail={
                    "error": "agent_not_ready",
                    "message": "This agent is still a draft. Its owner marks it ready before it can be shared.",
                },
            )
    # Feature gate: refuse to mint grants for a resource type disabled by
    # `is_resource_type_enabled` (all types are enabled unconditionally as of
    # v19 — this exists for a future type whose runtime enforcement isn't
    # wired up yet). Listing + deleting existing rows still works so
    # operators can clean up legacy data.
    from app.resource_types import is_resource_type_enabled

    if not is_resource_type_enabled(rt):
        raise HTTPException(
            status_code=422,
            detail=f"resource_type {rt.value!r} is not currently enabled.",
        )
    if not payload.resource_id.strip():
        raise HTTPException(status_code=400, detail="resource_id is required")
    if rt == ResourceType.AGENT:
        from src.personal_agent.provisioning import is_personal_agent

        if is_personal_agent(payload.resource_id.strip()):
            raise HTTPException(status_code=409, detail="personal_agent_not_shareable")
    if rt.value == "mcp_source":
        from app.api.mcp_policy import refuse_purchased_access_source

        refuse_purchased_access_source(payload.resource_id.strip(), user_id=user.get("id"), surface="grant_create")
    target_group = user_groups_repo().get(payload.group_id)
    if not target_group:
        raise HTTPException(status_code=404, detail="Group not found")
    if rt == ResourceType.DATA_PACKAGE_ACCESS_DECISION:
        from src.db import SYSTEM_EVERYONE_GROUP
        from src.repositories import package_access_requests_repo

        package_access_requests_repo()
        if payload.resource_id.strip() != rt.value:
            raise HTTPException(
                status_code=422,
                detail=f"resource_type {rt.value!r} is granted on itself: send resource_id {rt.value!r}",
            )
        if target_group.get("name") == SYSTEM_EVERYONE_GROUP:
            raise HTTPException(
                status_code=422,
                detail=f"resource_type {rt.value!r} cannot be granted to the Everyone group",
            )
    refuse_protected_right_on_unit_group(payload.group_id, rt.value)
    refuse_full_data_access_on_unchosen_group(payload.group_id, rt.value)
    _refuse_missing_resource(rt, payload.resource_id)
    # v49 ``requirement`` is part of the create-grant contract. Validate
    # the enum here so the 422 message matches the endpoint contract
    # rather than leaking a ValueError from the repo layer.
    if payload.requirement is not None and payload.requirement not in (
        "available",
        "required",
    ):
        raise HTTPException(
            status_code=422,
            detail="requirement must be 'available' or 'required'",
        )
    if payload.requirement == "required":
        _reject_required_on_user_published(rt, payload.resource_id)
    # Scope, validated here for the same reason as `requirement`: a 422 that
    # matches the endpoint contract beats a ValueError leaking from the repo.
    try:
        scope = normalize_scope(payload.scope)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if scope is not None and not takes_everyone_scope(rt.value):
        # Absent, not disabled — the choice does not exist for these types,
        # each for its own reason (see SCOPE_WITHHELD_TYPES). Accepting it
        # would store a claim no read path can honour.
        raise HTTPException(
            status_code=422,
            detail=f"resource_type {rt.value!r} does not take an everyone scope",
        )
    # The CARRIER is an invariant, and it is enforced in the REPOSITORY
    # (`ResourceGrantsPgRepository._carrier_or`) rather than here — this
    # endpoint is not the only writer of an everyone-scoped grant, so an
    # override at this one call site made the invariant true by coincidence
    # rather than by construction. All that is left to do here is refuse
    # early when there is no carrier to store the scope on, so the caller
    # gets a 409 instead of a row whose `group_id` is their own guess.
    if scope is not None and carrier_group_id() is None:
        raise HTTPException(status_code=409, detail="everyone_carrier_group_missing")
    return rt, scope


def _finish_create_grant(
    rt: ResourceType,
    payload: CreateGrantRequest,
    scope: str | None,
    grant_id: str,
    user: dict,
    conn: duckdb.DuckDBPyConnection,
    background_tasks: BackgroundTasks,
) -> dict:
    grants = resource_grants_repo()
    group_id = payload.group_id
    if payload.requirement == "required":
        # An everyone-scoped grant is deliberately NOT fanned out here: this
        # eager pass walks ONE group's members, and "every account" has no
        # group to walk (the carrier is a holder for the scope, not the
        # audience). The lock is still correct — `required_store_entity_ids`
        # resolves everyone-scoped rows for an account in no group at all —
        # so the card materializes on the member's next resolve instead of
        # on this write. Late, not wrong.
        _fanout_required_store_entity(rt, group_id, payload.resource_id)
    # Re-read with the group name joined for the response — and BEFORE the
    # audit, because for an everyone-scoped grant the repository stores the
    # CARRIER (`_carrier_or`) rather than the `group_id` the caller sent.
    # Auditing the payload named a group that never held the grant, and the
    # later `resource_grant.deleted` entry reads the stored row, so the two
    # halves of the trail disagreed about the same grant.
    rows = grants.list_all()
    fresh = next((r for r in rows if r["id"] == grant_id), None)
    if rt == ResourceType.MEMORY_DOMAIN:
        from src.brain_pages.access import close_tokens
        from src.brain_pages.sync import request_sync

        close_tokens(payload.resource_id)
        request_sync()
    if rt == ResourceType.MCP_SOURCE and fresh:
        from app.services.mcp_member_access import grant_new_group

        grant_new_group(payload.resource_id, fresh["group_id"])
    _audit(
        conn,
        user["id"],
        "resource_grant.created",
        f"grant:{grant_id}",
        {
            # The payload is the fallback only for the cannot-happen re-read
            # miss below: a created grant still deserves an audit row.
            "group_id": (fresh or {}).get("group_id") or group_id,
            "resource_type": rt.value,
            "resource_id": payload.resource_id,
            # An instance-wide grant is exactly the audit row an operator
            # goes looking for later, so the audience is part of it.
            "scope": scope,
        },
    )
    if not fresh:
        raise HTTPException(status_code=500, detail="Grant created but lookup failed")
    if rt == ResourceType.AGENT:
        granted_group = fresh.get("group_id") or group_id
        try:
            closed = approve_pending_for_grant(
                rt.value, payload.resource_id, granted_group, actor_id=user["id"], via="access_page"
            )
        except Exception:
            logger.exception(
                "access: grant %s created for agent %s but its share request could not be closed",
                grant_id,
                payload.resource_id,
            )
            closed = False
        if not closed:
            try:
                record_agent_share_added(payload.resource_id, granted_group, actor_id=user["id"], via="access_page")
            except Exception:
                logger.warning(
                    "access: could not record the share event for agent %s", payload.resource_id, exc_info=True
                )
    if rt == ResourceType.STORE_ENTITY:
        try:
            approve_pending_for_grant(
                rt.value, payload.resource_id, fresh["group_id"], actor_id=user["id"], via="access_page"
            )
        except Exception:
            logger.exception("access: grant %s created but its template share request could not be closed", grant_id)
        release_store_review(rt.value, payload.resource_id, background_tasks)
    if rt == ResourceType.MEMORY_DOMAIN_CURATION:
        return {**fresh, "reaches_nobody": _tell_new_curators(payload.resource_id, fresh["group_id"])}
    return fresh


def _tell_new_curators(domain_id: str, group_id: str) -> bool:
    from app.services.curator_notify import notify_new_curators
    from src.corporate_memory.sharing import DomainSharing

    try:
        notify_new_curators(domain_id, group_id)
    except Exception:
        logger.warning("access: could not tell group %s it now curates %s", group_id, domain_id, exc_info=True)
    return bool(DomainSharing.load().describe("all", [domain_id]).unshared_domains)


@router.post("/grants", response_model=GrantResponse, status_code=201)
def create_grant(
    payload: CreateGrantRequest,
    background_tasks: BackgroundTasks,
    user: dict = Depends(require_admin_not_agent_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    rt, scope = _check_create_grant(payload, user)
    access_level = _parsed_access_level(rt.value, payload.access_level)
    if access_level == EDIT_LEVEL and scope is not None:
        raise HTTPException(
            status_code=422, detail={"error": "invalid_access_level", "access_level": payload.access_level}
        )
    grants = resource_grants_repo()
    group_id = payload.group_id
    try:
        grant_id = grants.create(
            source=ACCESS_PAGE,
            group_id=group_id,
            resource_type=rt.value,
            resource_id=payload.resource_id,
            assigned_by=user.get("email"),
            requirement=payload.requirement,
            scope=scope,
            access_level=access_level,
        )
    except (duckdb.ConstraintException, sa_exc.IntegrityError) as exc:
        if _missing_resource_type(exc):
            raise _resource_not_found(rt.value, payload.resource_id) from exc
        raise HTTPException(
            status_code=409,
            detail="Grant already exists for this group/resource_type/resource_id",
        ) from exc
    fresh = _finish_create_grant(rt, payload, scope, grant_id, user, conn, background_tasks)
    return _grant_to_response(fresh)


def _fanout_required_store_entity(rt: ResourceType, group_id: str, resource_id: str) -> None:
    """Materialize installs for a newly-Required store entity.

    Curated plugins inherit "always in the stack" from ``user_plugin_optouts``
    presence semantics, but a store entity is served per-person out of
    ``user_store_installs`` — without this the lock would render on a card the
    user does not actually have. Members who join the group later are picked up
    by the resolve-time top-up (see ``required_store_entity_ids``).
    """
    if rt is not ResourceType.STORE_ENTITY:
        return
    from src.repositories import user_store_installs_repo

    user_store_installs_repo().install_for_group_members(group_id, resource_id)


def _reject_required_on_user_published(rt: ResourceType, resource_id: str) -> None:
    """ "In stack, locked" is admissible only on organization-published items.

    Requiring something means every member of the group must carry it and
    cannot remove it. That is an institutional commitment, so the organization
    has to be the publisher standing behind it — an admin cannot conscript a
    colleague's personal upload into everyone's stack.

    Other resource types are unaffected: curated ``marketplace_plugin`` rows are
    organization-published by construction (an admin registered the marketplace),
    and the data types have no publisher axis at all.
    """
    if rt is not ResourceType.STORE_ENTITY:
        return
    from src.repositories import store_entities_repo

    entity = store_entities_repo().get(resource_id)
    if not entity:
        raise HTTPException(status_code=404, detail="Store entity not found")
    if (entity.get("publisher_kind") or "user") != "organization":
        raise HTTPException(
            status_code=422,
            detail=(
                "requirement 'required' needs an organization-published item — publish it as the organization first"
            ),
        )


class UpdateGrantRequirementRequest(BaseModel):
    requirement: str | None = None
    access_level: str | None = Field(
        default=None, description='Collections only: "read" or "edit" ("reader" and "editor" are accepted too).'
    )


@router.put("/grants/{grant_id}", response_model=GrantResponse)
async def update_grant_requirement(
    grant_id: str,
    payload: UpdateGrantRequirementRequest,
    user: dict = Depends(require_admin_not_agent_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Update the ``requirement`` enum on an existing grant.

    The ``required → available`` downgrade path depends on the stack
    membership mode (``features.stack_auto_membership``, spec
    2026-08-07-default-chrome-ux-parity; flipped to default-on in Wave 0,
    2026-08). Auto-membership (the default): both ``required`` and
    ``available`` are automatically in every granted user's stack
    (``StackResolver.stack``), so the downgrade only lifts the "always
    downloaded locally" guarantee and no row is written. Classic (explicit
    opt-out via ``features.stack_auto_membership: false``): membership is
    the subscribe model, so the downgrade eagerly fans out
    ``user_stack_subscriptions`` rows to the group's members — the
    pre-redesign v49 behavior — or they would silently lose the resource.

    ``marketplace_plugin`` grants are the one remaining exception: plugin
    visibility is resolved by ``resolve_user_marketplace`` off
    ``user_plugin_optouts``, a separate (opt-out, not opt-in) mechanism
    outside the StackResolver's auto-membership — so a ``required →
    available`` downgrade there still fans out eagerly to keep every group
    member's served set from silently shrinking.
    """
    if payload.requirement is None and payload.access_level is None:
        raise HTTPException(status_code=400, detail="send requirement, access_level or both")
    if payload.requirement is not None and payload.requirement not in ("available", "required"):
        raise HTTPException(
            status_code=400,
            detail="requirement must be 'available' or 'required'",
        )
    grants = resource_grants_repo()
    existing = grants.get(grant_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Grant not found")
    guard_right_grant(existing["resource_type"], user, conn)
    _refuse_purchased_grant(existing, user, "grant_update")
    access_level = _parsed_access_level(existing["resource_type"], payload.access_level)
    if access_level == EDIT_LEVEL and existing.get("scope") is not None:
        raise HTTPException(
            status_code=422, detail={"error": "invalid_access_level", "access_level": payload.access_level}
        )
    if payload.requirement == "required":
        _reject_required_on_user_published(
            _validate_resource_type(existing["resource_type"]),
            existing["resource_id"],
        )
    if access_level is not None:
        prior_level = grants.update_access_level(grant_id, access_level)
        log_safe(
            user_id=user["id"],
            action="resource_grant.access_level_updated",
            resource=f"grant:{grant_id}",
            params={
                "prior": prior_level,
                "new": access_level,
                "resource_type": existing["resource_type"],
                "resource_id": existing["resource_id"],
                "group_id": existing["group_id"],
            },
        )
    if payload.requirement is None:
        fresh = next((r for r in grants.list_all() if r["id"] == grant_id), None)
        if not fresh:
            raise HTTPException(status_code=500, detail="Grant updated but lookup failed")
        return _grant_to_response(fresh)

    prior = grants.update_requirement(grant_id, payload.requirement)
    if payload.requirement == "required":
        _fanout_required_store_entity(
            _validate_resource_type(existing["resource_type"]),
            existing["group_id"],
            existing["resource_id"],
        )
    # marketplace_plugin soft-downgrade: required → available still needs the
    # eager opt-out fan-out (see docstring) — data_package/memory_domain do
    # not, since auto-membership already keeps them in every granted user's
    # stack regardless of requirement tier.
    if prior == "required" and payload.requirement == "available" and existing["resource_type"] == "marketplace_plugin":
        # Plugin subscriptions live in ``user_plugin_optouts`` (read by
        # ``resolve_user_marketplace``), not ``user_stack_subscriptions``
        # — fanning out to the stack table would let every group
        # member's served set silently shrink on downgrade.
        # resource_id format is ``<marketplace_slug>/<plugin_name>``.
        from src.repositories import user_curated_subscriptions_repo

        slug, _, plugin_name = existing["resource_id"].partition("/")
        if plugin_name:
            user_curated_subscriptions_repo().subscribe_group_members(
                existing["group_id"],
                slug,
                plugin_name,
            )
    elif prior == "required" and payload.requirement == "available":
        # Classic stack mode (spec 2026-08-07-default-chrome-ux-parity,
        # explicit opt-out via features.stack_auto_membership=false):
        # membership is the subscribe model, so a required → available
        # downgrade MUST eagerly materialize subscriptions for the group's
        # members — the pre-redesign v49 fan-out verbatim — or every member
        # silently loses the resource from their stack. Under
        # auto-membership (the default) the grant itself keeps the resource
        # in every member's stack, so no row needs writing.
        from app.instance_config import get_stack_auto_membership

        if not get_stack_auto_membership():
            from src.repositories import user_stack_subscriptions_repo

            user_stack_subscriptions_repo().subscribe_group_members(
                existing["group_id"],
                existing["resource_type"],
                existing["resource_id"],
            )

    _audit(
        conn,
        user["id"],
        "resource_grant.requirement_updated",
        f"grant:{grant_id}",
        {
            "prior": prior,
            "new": payload.requirement,
            "resource_type": existing["resource_type"],
            "resource_id": existing["resource_id"],
            "group_id": existing["group_id"],
        },
    )

    # Re-read with the group name joined for the response.
    rows = grants.list_all()
    fresh = next((r for r in rows if r["id"] == grant_id), None)
    if not fresh:
        raise HTTPException(status_code=500, detail="Grant updated but lookup failed")
    return _grant_to_response(fresh)


def _check_delete_grant(grant_id: str, user: dict, *, last_group_check: bool = True) -> dict:
    existing = resource_grants_repo().get(grant_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Grant not found")
    guard_right_grant(existing["resource_type"], user)
    _refuse_purchased_grant(existing, user, "grant_delete")
    if last_group_check and existing["resource_type"] == ResourceType.MCP_SOURCE.value:
        from app.services.mcp_member_access import is_last_group

        if is_last_group(existing["resource_id"]):
            raise HTTPException(
                status_code=409,
                detail={
                    "error": "member_access_last_group",
                    "message": (
                        "This is the last group this MCP source is enabled for. Removing it would make the "
                        "source visible to everyone. Change the groups with `agnes admin mcp source "
                        "member-access set`, or turn Member Access off first with `member-access clear`."
                    ),
                },
            )

    # The v39 guard that refused this delete for an Automatic-for-everyone
    # plugin is gone, with the fanout that made it necessary. Marking a plugin
    # Automatic used to WRITE a grant into every group; revoking one of those
    # punched a silent hole in the mandatory tier, so the endpoint refused with
    # 409 cannot_revoke_system_grant.
    #
    # Nothing writes those rows now — the flag is resolved at read time — so a
    # marketplace_plugin grant on an Automatic plugin is, by construction, one
    # an admin set BY HAND. Refusing here would trap the admin's own row and
    # make it unrevocable for as long as the flag is on. It is also no longer
    # load-bearing: deleting it cannot remove the plugin from anyone, because
    # the flag serves it regardless. Turning the plugin Optional again is the
    # one control that changes that, and it lives on /admin/marketplaces.
    return existing


def _finish_delete_grant(grant_id: str, existing: dict, user: dict, conn: duckdb.DuckDBPyConnection) -> None:

    # v24: re-grant of the same plugin must reset every user to the default
    # (subscribed). Drop matching subscriptions at the same time we drop the
    # grant so state stays consistent — see
    # src/repositories/user_curated_subscriptions.py.
    optouts_dropped = 0
    if existing["resource_type"] == ResourceType.MEMORY_DOMAIN.value:
        from src.brain_pages.access import close_tokens
        from src.brain_pages.sync import request_sync

        close_tokens(str(existing["resource_id"]))
        request_sync()
    if existing["resource_type"] == "mcp_source":
        from app.services.mcp_member_access import revoke_group

        revoke_group(existing["resource_id"], existing["group_id"])
    if existing["resource_type"] == "marketplace_plugin":
        rid = existing["resource_id"] or ""
        if "/" in rid:
            mp_id, plugin_name = rid.split("/", 1)
            from src.repositories import user_curated_subscriptions_repo

            optouts_dropped = user_curated_subscriptions_repo().delete_for_plugin(
                mp_id,
                plugin_name,
            )
        try:
            from app.marketplace_server import packager

            packager.invalidate_etag_cache()
        except Exception:
            pass

    _audit(
        conn,
        user["id"],
        "resource_grant.deleted",
        f"grant:{grant_id}",
        {
            "group_id": existing["group_id"],
            "resource_type": existing["resource_type"],
            "resource_id": existing["resource_id"],
            "optouts_dropped": optouts_dropped,
        },
    )
    if existing["resource_type"] == ResourceType.AGENT.value:
        record_agent_share_removed(
            existing["resource_id"], existing["group_id"], actor_id=user["id"], via="access_page"
        )


@router.delete("/grants/{grant_id}", status_code=204)
def delete_grant(
    grant_id: str,
    user: dict = Depends(require_admin_not_agent_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    existing = _check_delete_grant(grant_id, user)
    _delete_one_grant(grant_id, existing)
    _finish_delete_grant(grant_id, existing, user, conn)


def _delete_one_grant(grant_id: str, existing: dict) -> None:
    from src.repositories import use_pg

    grants = resource_grants_repo()
    guarded = _member_access_sources([existing])
    if not (guarded and use_pg()):
        grants.delete(grant_id)
        return
    from src.db_pg import get_engine

    try:
        with get_engine().begin() as tx:
            grants.lock_for_resource(ResourceType.MCP_SOURCE.value, guarded[0], conn=tx)
            grants.delete(grant_id, conn=tx)
            _refuse_ungated_sources(grants, guarded, tx)
    except McpSourceLeftUngated as exc:
        raise HTTPException(status_code=409, detail=_LAST_GROUP_RACE) from exc


_BATCH_STATUS_ERRORS = {400: "invalid", 404: "not_found", 409: "conflict", 422: "invalid"}


class GrantBatchItem(BaseModel):
    op: Literal["create", "delete"]
    grant_id: str | None = None
    group_id: str | None = None
    resource_type: str | None = None
    resource_id: str | None = None
    requirement: str | None = None
    scope: str | None = None


class GrantBatchRequest(BaseModel):
    items: list[GrantBatchItem] = Field(min_length=1, max_length=500)


class GrantBatchItemError(BaseModel):
    index: int
    status: int
    error: str
    message: str


class GrantBatchResponse(BaseModel):
    created: list[GrantResponse]
    deleted: list[str]
    follow_up_failed: list[str] = []


def _batch_item_error(index: int, exc: HTTPException) -> GrantBatchItemError:
    detail = exc.detail
    if isinstance(detail, dict):
        error = str(detail.get("error") or _BATCH_STATUS_ERRORS.get(exc.status_code, "invalid"))
        message = str(detail.get("message") or error)
    else:
        message = str(detail)
        error = message if message and " " not in message else _BATCH_STATUS_ERRORS.get(exc.status_code, "invalid")
    return GrantBatchItemError(index=index, status=exc.status_code, error=error, message=message)


def _missing_resource_items(
    exc: Exception, creates: list[tuple[int, CreateGrantRequest, ResourceType, str | None]]
) -> list[GrantBatchItemError]:
    resource_type = _missing_resource_type(exc)
    if resource_type is None:
        return []
    candidates = [(index, request) for index, request, rt, _scope in creates if rt.value == resource_type]
    detail = getattr(getattr(getattr(exc, "orig", None), "diag", None), "message_detail", None) or ""
    named = [(index, request) for index, request in candidates if f"=({request.resource_id})" in detail]
    return [
        _batch_item_error(index, _resource_not_found(resource_type, request.resource_id)) for index, request in named
    ]


def _refuse_batch(user: dict, errors: list[GrantBatchItemError], total: int) -> None:
    log_safe(
        user_id=user.get("id"),
        action="resource_grant.batch_applied",
        result="error.refused",
        params={"items": total, "errors": len(errors)},
    )
    raise HTTPException(
        status_code=422,
        detail={
            "error": "grant_batch_refused",
            "message": "Nothing was changed: fix the listed items and send the batch again.",
            "items": [e.model_dump() for e in errors],
        },
    )


def _mcp_last_group_errors(
    creates: list[tuple[int, CreateGrantRequest, ResourceType, str | None]],
    deletes: list[tuple[int, str, dict]],
) -> list[GrantBatchItemError]:
    from app.services.mcp_member_access import get_member_access, member_access_group_ids

    removed: dict[str, list[tuple[int, str]]] = {}
    for index, _grant_id, existing in deletes:
        if existing["resource_type"] == ResourceType.MCP_SOURCE.value:
            removed.setdefault(existing["resource_id"], []).append((index, existing["group_id"]))
    added: dict[str, set[str]] = {}
    for _index, request, rt, _scope in creates:
        if rt == ResourceType.MCP_SOURCE:
            added.setdefault(request.resource_id.strip(), set()).add(request.group_id)
    errors: list[GrantBatchItemError] = []
    for source_id, items in removed.items():
        if get_member_access(source_id) is None:
            continue
        remaining = set(member_access_group_ids(source_id)) - {gid for _i, gid in items}
        if remaining | added.get(source_id, set()):
            continue
        errors.extend(
            GrantBatchItemError(
                index=i,
                status=409,
                error="member_access_last_group",
                message="After this batch the MCP source would be enabled for no group, which makes it visible to everyone.",
            )
            for i, _gid in items
        )
    return errors


class McpSourceLeftUngated(Exception):
    pass


def _member_access_sources(rows: Any) -> list[str]:
    from app.services.mcp_member_access import get_member_access

    ids = sorted({r["resource_id"] for r in rows if r["resource_type"] == ResourceType.MCP_SOURCE.value})
    return [sid for sid in ids if get_member_access(sid) is not None]


def _refuse_ungated_sources(grants: Any, source_ids: list[str], conn: Any) -> None:
    for source_id in source_ids:
        if grants.lock_for_resource(ResourceType.MCP_SOURCE.value, source_id, conn=conn) == 0:
            raise McpSourceLeftUngated(source_id)


_LAST_GROUP_RACE = {
    "error": "member_access_last_group",
    "message": (
        "Another change removed this MCP source's other groups first; this one would leave it enabled for no "
        "group, which makes it visible to everyone. Nothing was changed."
    ),
}


def _write_batch(
    creates: list[tuple[int, CreateGrantRequest, ResourceType, str | None]],
    deletes: list[tuple[int, str, dict]],
    user: dict,
) -> list[str]:
    from src.repositories import use_pg

    grants = resource_grants_repo()

    def write(conn: Any) -> list[str]:
        created_ids = [
            grants.create(
                source=ACCESS_PAGE,
                group_id=request.group_id,
                resource_type=rt.value,
                resource_id=request.resource_id,
                assigned_by=user.get("email"),
                requirement=request.requirement,
                scope=scope,
                conn=conn,
            )
            for _index, request, rt, scope in creates
        ]
        for _index, grant_id, _existing in deletes:
            grants.delete(grant_id, conn=conn)
        return created_ids

    if use_pg():
        from src.db_pg import get_engine

        guarded = _member_access_sources(existing for _i, _g, existing in deletes)
        with get_engine().begin() as conn:
            for source_id in guarded:
                grants.lock_for_resource(ResourceType.MCP_SOURCE.value, source_id, conn=conn)
            created_ids = write(conn)
            _refuse_ungated_sources(grants, guarded, conn)
            return created_ids
    return _write_batch_compensating(grants, creates, deletes, user)


def _write_batch_compensating(
    grants: Any,
    creates: list[tuple[int, CreateGrantRequest, ResourceType, str | None]],
    deletes: list[tuple[int, str, dict]],
    user: dict,
) -> list[str]:
    created_ids: list[str] = []
    removed: list[dict] = []
    try:
        for _index, request, rt, scope in creates:
            created_ids.append(
                grants.create(
                    source=ACCESS_PAGE,
                    group_id=request.group_id,
                    resource_type=rt.value,
                    resource_id=request.resource_id,
                    assigned_by=user.get("email"),
                    requirement=request.requirement,
                    scope=scope,
                )
            )
        for _index, grant_id, existing in deletes:
            grants.delete(grant_id)
            removed.append(existing)
    except Exception:
        for grant_id in created_ids:
            grants.delete(grant_id)
        for row in removed:
            grants.create(
                source=row.get("source"),
                group_id=row["group_id"],
                resource_type=row["resource_type"],
                resource_id=row["resource_id"],
                assigned_by=row.get("assigned_by"),
                requirement=row.get("requirement"),
                scope=row.get("scope"),
            )
        raise
    return created_ids


@router.post("/grants:batch", response_model=GrantBatchResponse)
def batch_grants(
    payload: GrantBatchRequest,
    background_tasks: BackgroundTasks,
    user: dict = Depends(require_admin_not_agent_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Create and revoke several grants in one all-or-nothing request.

    Every item is checked exactly as ``POST /grants`` and ``DELETE /grants/{id}``
    check it, except that an MCP source's last-group rule is checked against the
    groups left after the whole batch. When any item is refused nothing is
    written, and the ``422`` body lists each refused item with its index,
    status and error code. When every item passes, all rows are written in one
    transaction, then each item runs the same follow-up work and writes the
    same audit row as its single-item route. A grant whose follow-up work
    failed is listed in ``follow_up_failed``; its row is written.
    """
    grants = resource_grants_repo()
    errors: list[GrantBatchItemError] = []
    creates: list[tuple[int, CreateGrantRequest, ResourceType, str | None]] = []
    deletes: list[tuple[int, str, dict]] = []
    seen_keys: set[tuple[str, str, str]] = set()
    seen_ids: set[str] = set()
    for index, item in enumerate(payload.items):
        try:
            if item.op == "create":
                if not (item.group_id and item.resource_type and item.resource_id):
                    raise HTTPException(
                        status_code=422,
                        detail={
                            "error": "invalid",
                            "message": "create needs group_id, resource_type and resource_id",
                        },
                    )
                request = CreateGrantRequest(
                    group_id=item.group_id,
                    resource_type=item.resource_type,
                    resource_id=item.resource_id,
                    requirement=item.requirement,
                    scope=item.scope,
                )
                rt, scope = _check_create_grant(request, user)
                holder = (carrier_group_id() if scope is not None else None) or request.group_id
                key = (holder, rt.value, request.resource_id)
                if key in seen_keys:
                    raise HTTPException(status_code=409, detail="duplicate_in_batch")
                seen_keys.add(key)
                if grants.has_grant([holder], rt.value, request.resource_id, include_everyone=False):
                    raise HTTPException(status_code=409, detail="grant_exists")
                creates.append((index, request, rt, scope))
            else:
                if not item.grant_id:
                    raise HTTPException(
                        status_code=422, detail={"error": "invalid", "message": "delete needs grant_id"}
                    )
                if item.grant_id in seen_ids:
                    raise HTTPException(status_code=409, detail="duplicate_in_batch")
                seen_ids.add(item.grant_id)
                deletes.append((index, item.grant_id, _check_delete_grant(item.grant_id, user, last_group_check=False)))
        except HTTPException as exc:
            errors.append(_batch_item_error(index, exc))
        except RequiresPostgresBackend as exc:
            errors.append(
                GrantBatchItemError(index=index, status=501, error="requires_postgres_backend", message=str(exc))
            )
    errors.extend(_mcp_last_group_errors(creates, deletes))
    if errors:
        _refuse_batch(user, sorted(errors, key=lambda e: e.index), len(payload.items))

    try:
        created_ids = _write_batch(creates, deletes, user)
    except McpSourceLeftUngated as exc:
        ungated = exc.args[0]
        _refuse_batch(
            user,
            [
                GrantBatchItemError(index=i, status=409, **_LAST_GROUP_RACE)
                for i, _g, existing in deletes
                if existing["resource_type"] == ResourceType.MCP_SOURCE.value and existing["resource_id"] == ungated
            ],
            len(payload.items),
        )
        raise
    except (duckdb.ConstraintException, sa_exc.IntegrityError) as exc:
        missing = _missing_resource_items(exc, creates)
        if missing:
            _refuse_batch(user, missing, len(payload.items))
        log_safe(
            user_id=user.get("id"),
            action="resource_grant.batch_applied",
            result="error.conflict",
            params={"items": len(payload.items)},
        )
        raise HTTPException(
            status_code=409,
            detail={
                "error": "grant_batch_conflict",
                "message": "Another change to these grants landed first. Nothing was changed; reload and try again.",
            },
        ) from exc

    created: list[GrantResponse] = []
    follow_up_failed: list[str] = []
    for (_index, request, rt, scope), grant_id in zip(creates, created_ids):
        try:
            created.append(
                _grant_to_response(_finish_create_grant(rt, request, scope, grant_id, user, conn, background_tasks))
            )
        except Exception:
            logger.exception("grants:batch: grant %s written but its follow-up work failed", grant_id)
            follow_up_failed.append(grant_id)
    for _index, grant_id, existing in deletes:
        try:
            _finish_delete_grant(grant_id, existing, user, conn)
        except Exception:
            logger.exception("grants:batch: grant %s removed but its follow-up work failed", grant_id)
            follow_up_failed.append(grant_id)
    log_safe(
        user_id=user.get("id"),
        action="resource_grant.batch_applied",
        result="success",
        params={"created": len(created_ids), "deleted": len(deletes), "follow_up_failed": len(follow_up_failed)},
    )
    return GrantBatchResponse(
        created=created,
        deleted=[grant_id for _i, grant_id, _e in deletes],
        follow_up_failed=follow_up_failed,
    )


# ---------------------------------------------------------------------------
# User-centric views — back the /admin/users/{id} detail page.
# ---------------------------------------------------------------------------


class UserMembershipResponse(BaseModel):
    group_id: str
    group_name: str
    is_system: bool = False
    # 'system' | 'custom' | 'google_sync' — same shared helper as
    # /api/admin/groups + /api/users so the user detail page colors the
    # membership chips identically to the user list and the groups page.
    origin: str = "custom"
    source: str
    added_at: str | None = None
    added_by: str | None = None
    group_display_name: str = ""


class AddUserToGroupRequest(BaseModel):
    group_id: str


@router.get(
    "/users/{user_id}/memberships",
    response_model=list[UserMembershipResponse],
)
async def list_user_memberships(
    user_id: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Groups a user belongs to, joined with group metadata for display.

    Includes ``source`` so the UI can distinguish admin-managed memberships
    (deletable from this page) from Google-synced or system-seeded ones
    (read-only — managed by their own writer).
    """
    target = users_repo().get_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    rows = with_listed_super_admin_membership(target, user_group_members_repo().list_groups_with_meta_for_user(user_id))
    viewer_super = is_super_admin_session(user, conn)
    return [
        UserMembershipResponse(
            group_id=r["group_id"],
            group_name=r["name"],
            is_system=bool(r["is_system"]),
            origin=_derive_origin(
                {"is_system": bool(r["is_system"]), "name": r["name"], "created_by": r["created_by"]}
            ),
            source=r["source"],
            added_at=None,
            added_by=None,
            group_display_name=_display_name(r),
        )
        for r in rows
        if not _hidden_from_viewer(r, viewer_super)
    ]


@router.post(
    "/users/{user_id}/memberships",
    response_model=UserMembershipResponse,
    status_code=201,
)
async def add_user_to_group(
    user_id: str,
    payload: AddUserToGroupRequest,
    user: dict = Depends(require_admin_not_agent_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
    confirmed: bool = Depends(confirm_owned_write),
):
    """Add a user to a group from the user-centric page.

    Mirror of POST /api/admin/groups/{id}/members but keyed on the user.
    Writes ``source='admin'`` so the row survives Google sync; the Super Admin
    group gets ``source='super_admin'``, the source that confers the role.
    """
    target = users_repo().get_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    group = user_groups_repo().get(payload.group_id)
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")
    guard_membership_change(group, user, conn)
    guard_group_write(group, user, confirmed)
    source = _add_membership(target, group, user, already="Already a member")
    _audit(
        conn,
        user["id"],
        "user_group.member_added",
        f"user:{user_id}",
        {"group_id": payload.group_id, "group_name": group["name"]},
    )
    return UserMembershipResponse(
        group_id=payload.group_id,
        group_name=group["name"],
        is_system=bool(group.get("is_system", False)),
        origin=_derive_origin(
            {
                "is_system": bool(group.get("is_system", False)),
                "name": group["name"],
                "created_by": group.get("created_by"),
            }
        ),
        source=source,
        added_at=None,
        added_by=user.get("email"),
        group_display_name=_display_name(group),
    )


@router.delete(
    "/users/{user_id}/memberships/{group_id}",
    status_code=204,
)
async def remove_user_from_group(
    user_id: str,
    group_id: str,
    user: dict = Depends(require_admin_not_agent_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
    confirmed: bool = Depends(confirm_owned_write),
):
    """Remove a user from a group from the user-centric page.

    Only deletes admin-source rows (Google-sync / system-seed managed
    elsewhere). Last-admin guard: refuse to remove anyone from Admin
    when they are the only active admin — recovery from zero admins
    requires direct DB access.
    """
    group = user_groups_repo().get(group_id)
    if not group:
        raise HTTPException(status_code=404, detail="Group not found")
    guard_membership_change(group, user, conn)
    guard_group_write(group, user, confirmed)
    if group["name"] == "Admin" and is_user_admin(user_id, conn) and users_repo().count_admins(active_only=True) <= 1:
        raise HTTPException(
            status_code=409,
            detail="Cannot remove the last admin — at least one user must remain in the Admin group",
        )
    if group["name"] == "Everyone":
        raise HTTPException(
            status_code=409,
            detail="Everyone is automatic membership — every active account belongs to it and it cannot be removed individually",
        )
    _remove_membership(user_id, group)
    _audit(
        conn,
        user["id"],
        "user_group.member_removed",
        f"user:{user_id}",
        {"group_id": group_id, "group_name": group["name"]},
    )


class SuperAdminResponse(BaseModel):
    user_id: str | None = None
    email: str
    name: str | None = None
    active: bool = True
    listed: bool = False
    source: str | None = None


class SuperAdminsResponse(BaseModel):
    mode: str
    super_admins: list[SuperAdminResponse]


class AddSuperAdminRequest(BaseModel):
    email: str


@router.get("/super-admins", response_model=SuperAdminsResponse)
def list_super_admins(user: dict = Depends(require_super_admin)):
    """Everyone who is a super admin: the addresses listed in ``access.super_admins`` and the members of the
    Super Admin group. A listed address that has no account yet is shown without a ``user_id``."""
    listed = listed_super_admin_emails()
    rows: dict[str, SuperAdminResponse] = {}
    for member in list_super_admin_members():
        key = str(member["email"]).strip().lower()
        rows[key] = SuperAdminResponse(
            user_id=member["id"],
            email=member["email"],
            name=member.get("name"),
            active=bool(member.get("active", True)),
            listed=key in listed,
            source=member["source"],
        )
    for email in sorted(listed - set(rows)):
        account = users_repo().get_by_email_ci(email)
        rows[email] = SuperAdminResponse(
            user_id=account["id"] if account else None,
            email=account["email"] if account else email,
            name=account.get("name") if account else None,
            active=bool(account.get("active", True)) if account else False,
            listed=True,
        )
    return SuperAdminsResponse(mode=super_admin_status(), super_admins=[rows[key] for key in sorted(rows)])


@router.post("/super-admins", response_model=SuperAdminResponse, status_code=201)
def add_super_admin(
    payload: AddSuperAdminRequest,
    user: dict = Depends(require_super_admin_not_agent_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Make an existing account a super admin. Only a super admin, and only while super admin mode is on."""
    guard_super_admin_change(user, conn)
    target = users_repo().get_by_email_ci((payload.email or "").strip())
    if not target:
        raise HTTPException(status_code=404, detail=f"User {payload.email!r} not found")
    if not _grant_super_admin(target, user):
        raise HTTPException(
            status_code=409,
            detail={"error": "already_super_admin", "message": f"{target['email']} is already a super admin."},
        )
    _audit(conn, user["id"], "super_admin.added", f"user:{target['id']}", {"user_email": target["email"]})
    return SuperAdminResponse(
        user_id=target["id"],
        email=target["email"],
        name=target.get("name"),
        active=bool(target.get("active", True)),
        listed=is_listed_account(target),
        source=SUPER_ADMIN_MEMBERSHIP_SOURCE,
    )


@router.delete("/super-admins/{user_id}", status_code=204)
def remove_super_admin(
    user_id: str,
    user: dict = Depends(require_super_admin_not_agent_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Take the role away from a super admin added here. A listed address can only be removed in instance.yaml."""
    guard_super_admin_change(user, conn)
    if not _revoke_super_admin(user_id):
        raise HTTPException(
            status_code=404,
            detail={"error": "not_a_super_admin", "message": "This account is not a member of the super admins."},
        )
    _audit(conn, user["id"], "super_admin.removed", f"user:{user_id}", {"user_id": user_id})


class UserShareGrant(BaseModel):
    group_id: str | None = None
    group: str | None = None
    by_owner: bool
    by: str
    requirement: str


class UserShareItem(BaseModel):
    kind: str
    id: str
    name: str
    href: str | None = None
    grants: list[UserShareGrant]


class UserSharesResponse(BaseModel):
    owned: list[UserShareItem]
    shared: int
    kinds_covered: list[str]
    kinds_missing: list[str]


@router.get("/users/{user_id}/shares", response_model=UserSharesResponse)
def user_shares(user_id: str, user: dict = Depends(require_admin)):
    """What this person owns that is shared, and with which groups."""
    target = users_repo().get_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    return shares_owned_by(str(target["id"]))


class EffectiveAccessItem(BaseModel):
    resource_type: str
    resource_id: str
    #: `[{group_id, group_name, kind}]` — WHO each grant on this resource
    #: reaches the person through. `kind` is `"group"` or `"scope"`; on a
    #: scope row `group_id` is the `everyone` sentinel and NOT the carrier
    #: group's id, which this payload must never surface (#2254): the account
    #: is typically not a member of it, so naming it would answer the reader's
    #: "through which of their groups?" with a group that has nothing to do
    #: with them.
    via_groups: list[dict]
    #: Human name for `resource_id`, resolved through the SAME
    #: `ResourceTypeSpec.list_blocks()` projection `/api/admin/access-overview`
    #: uses, so the two surfaces cannot disagree about what a thing is called.
    #: Falls back to the id when a grant no longer resolves — a dangling grant
    #: is a real state and must render as itself rather than vanish.
    name: str | None = None
    #: Where a reader can open the thing, when the type has a page for it.
    href: str | None = None
    #: True when the id could not be resolved to a live resource at all.
    unresolved: bool = False


def _via(grant: dict) -> dict:
    """One `via_groups` entry, from a row `grants_reaching_user` tagged.

    The field keeps its name and its two original keys — three readers
    (`/settings/profile`, `/admin/users/{id}`, the Access page's person lens) print
    `group_name` and link on `group_id` — and gains `kind`, which is what
    lets a reader tell a group from the audience that is not one without
    recognising the sentinel.
    """
    name = grant["audience_name"]
    if grant["audience_kind"] == AUDIENCE_KIND_GROUP and name:
        name = group_display_name({"is_system": True, "name": name})
    return {
        "group_id": grant["audience"],
        "group_name": name,
        "kind": grant["audience_kind"],
    }


def _resource_display_index(types_needed: set, scope: ReadScope | None = None) -> dict:
    """`(resource_type, resource_id)` -> `{"name", "href"}` for the types asked for.

    Both effective-access surfaces — `/settings/profile` and `/admin/users/{id}` —
    rendered raw primary keys: `DATA PACKAGE pkg_03ab1c829864`, `MEMORY DOMAIN
    md_24992ef123b2`, `CHAT chat`. These are the two screens a member opens to
    answer "what do I have" and an admin opens to answer "why can she see
    that", and neither answered it.

    The names were always one call away: `/api/admin/access-overview`, on the
    neighbouring page, resolves every one through each type's `list_blocks()`
    projection. This reuses that projection rather than adding a second source
    of truth, so a rename lands on both surfaces at once.

    Only the types actually granted are projected — `list_blocks()` reads the
    whole table for its type, and an instance grants a handful of the sixteen
    registered types.
    """
    from app.resource_types import RESOURCE_TYPES, ResourceType, list_blocks_for

    index: dict = {}
    for raw in types_needed:
        try:
            spec = RESOURCE_TYPES.get(ResourceType(raw))
        except ValueError:
            continue  # a grant naming a type this build does not register
        if spec is None:
            continue
        try:
            blocks = list_blocks_for(spec, scope)
        except Exception:
            # One unreadable projection must not blank the whole page; those
            # rows fall back to their ids.
            logger.exception("effective-access: list_blocks failed for %s", raw)
            continue
        for block in blocks or []:
            for item in block.get("items") or []:
                rid = item.get("resource_id")
                if not rid:
                    continue
                slug = item.get("slug")
                index[(raw, str(rid))] = {
                    "name": item.get("name") or str(rid),
                    "href": f"/catalog/p/{slug}" if raw == "data_package" and slug else None,
                }
    return index


class TablePolicyDiagnosis(BaseModel):
    """Per-table access-policy self-audit (table access policies design
    doc §10.2, §16). Always present on every table entry, never omitted —
    a non-policied table reports ``applies=False`` rather than dropping the
    key, so a caller can rely on one shape instead of branching on key
    presence (documented choice; the design doc leaves this pick open).

    ``applies`` is a STRUCTURAL fact about the table — it carries an
    ``access_policy_sql`` — independent of whether THIS persona is actually
    filtered by it: an admin-bypass target (§12) still reports
    ``applies=True`` for a policied table, with ``rows_visible`` showing
    the unfiltered count instead (exactly what a live read with that
    identity would return).

    ``note`` is additional human-readable context beyond the fixed
    ``reason`` enum — e.g. why ``rows_visible`` is ``null`` despite
    ``reason='ok'`` (a remote/BigQuery table, counted-skipped to avoid a
    live scan), or which mapping table + ``last_sync`` produced
    ``reason='mapping_empty'``. ``None`` when the reason is self-explanatory.
    """

    applies: bool
    rows_visible: int | None = None
    # 'ok' | 'empty_slice' | 'mapping_empty' | 'policy_error'
    # | 'identity_unresolvable' | 'not_granted'
    #
    # `not_granted` is the one reason that is NOT about the policy: the
    # table never reaches this principal at all, so no policy is evaluated
    # for it and `rows_visible` is 0 by RBAC rather than by a row filter.
    # It only ever appears on an entry with `readable=False` (see
    # `TableAccessDiagnosis`), and it exists because the honest answer to
    # "Agnes shows her nothing" has to be able to name a table she cannot
    # read -- reporting only the readable ones made the absent tables
    # indistinguishable from tables that do not exist.
    reason: str
    note: str | None = None


class TableAccessDiagnosis(BaseModel):
    table_id: str
    policy: TablePolicyDiagnosis
    # False when the table does not reach this principal at all (no data
    # package granted to any of their groups carries it). Defaults True so
    # the positive-only callers -- and any stored/replayed payload written
    # before this field existed -- keep their existing meaning.
    readable: bool = True


class AddablePackage(BaseModel):
    id: str
    name: str | None = None


class TableStackHint(BaseModel):
    """A table the caller cannot read yet but is entitled to: data packages
    already granted to them carry it and are not in their stack, so a
    subscription is all that is missing. Only ever names packages the caller
    can already browse."""

    table_id: str
    available_in: list[AddablePackage]


class EffectiveAccessResponse(BaseModel):
    is_admin: bool
    items: list[EffectiveAccessItem]
    # §10.2 — one entry per table this principal can actually read, in the
    # STACK-GATED sense `src.rbac.get_accessible_tables` already uses for
    # authorization — NOT the legacy per-table `resource_grants` rows
    # `items` above carries (those are a no-op for analyst visibility, see
    # `can_access_table`'s own docstring, and for a typical analyst whose
    # access flows entirely through a data-package stack `items` would
    # carry zero `resource_type='table'` rows at all). Additive: `items`
    # keeps its existing shape and meaning untouched.
    tables: list[TableAccessDiagnosis] = []
    table_stack_hint: TableStackHint | None = None


def _table_stack_hint(user: dict, table: str | None, conn: duckdb.DuckDBPyConnection) -> TableStackHint | None:
    if not table:
        return None
    from src.rbac import unsubscribed_package_hint

    hint = unsubscribed_package_hint(user, table, conn)
    return TableStackHint(**hint) if hint else None


def _table_access_diagnoses(
    principal: dict,
    conn: duckdb.DuckDBPyConnection,
    *,
    include_unreachable: bool = False,
) -> list[TableAccessDiagnosis]:
    """§10.2 — one :class:`TableAccessDiagnosis` per table ``principal`` can
    actually read. Internal tables (``agnes_sessions`` / ``_telemetry`` /
    ``_audit``) have their own row-level RBAC and no ``table_registry`` row
    at all — they never carry an access policy, so they are skipped rather
    than reported with a trivially-false ``applies``.

    ``include_unreachable`` adds an entry for every OTHER registered table —
    ``readable=False``, ``reason='not_granted'``, ``rows_visible=0`` — so a
    reader asking "why does Agnes show her nothing in ``orders``?" gets an
    answer rather than an absence. Positive-only, this surface could not
    tell "she reaches it and the row filter empties it" apart from "she
    never reaches it at all"; both rendered as a missing row.

    It is OFF by default, and the caller that turns it on is the ADMIN
    endpoint. On the self-service surface the extra entries would hand a
    non-admin the id of every table on the instance, including the ones no
    grant of theirs reaches — a disclosure this ticket has no business
    widening. The unreachable half is an operator's answer about somebody
    else, so it is served where an operator is already authenticated as one.
    No policy runs for these rows (there is nothing to run it against), so
    they cost one registry read, not a ``COUNT(*)`` each.
    """
    from src.rbac import get_accessible_tables
    from src.repositories import table_registry_repo

    accessible = get_accessible_tables(principal, conn)
    repo = table_registry_repo()
    if accessible is None:
        # Admin bypass — every registered table is reachable, so there is no
        # unreachable remainder to add even when asked for one.
        rows = repo.list_all()
        unreachable: list[dict] = []
    else:
        by_id = {row["id"]: row for row in repo.list_all()} if accessible or include_unreachable else {}
        rows = [by_id[table_id] for table_id in accessible if table_id in by_id]
        reachable_ids = {row["id"] for row in rows}
        unreachable = [row for row in by_id.values() if row["id"] not in reachable_ids] if include_unreachable else []

    out = [
        TableAccessDiagnosis(table_id=row["id"], policy=TablePolicyDiagnosis(**_table_policy_diagnosis(row, principal)))
        for row in sorted(rows, key=lambda r: r["id"])
    ]
    out.extend(
        TableAccessDiagnosis(
            table_id=row["id"],
            readable=False,
            policy=TablePolicyDiagnosis(
                # `applies` stays STRUCTURAL, exactly as the class docstring
                # says: it answers "does this table carry a policy", not
                # "was this persona filtered by one". A policied table they
                # cannot reach still carries its policy.
                applies=bool(row.get("access_policy_sql")),
                rows_visible=0,
                reason="not_granted",
                note=_not_granted_note(row),
            ),
        )
        for row in sorted(unreachable, key=lambda r: r["id"])
    )
    return out


def _not_granted_note(row: dict) -> str:
    """The ``note`` for an unreachable (``reason='not_granted'``) row.

    Most registered tables reach a principal (or don't) through the
    data-package stack -- `src.rbac.get_accessible_tables` folding in every
    group's granted packages -- so the ordinary remedy is "get a data
    package with this table granted to one of your groups".

    ``source_type == 'collection'`` tables are the one exception:
    `get_accessible_tables` grants them through collection ownership/sharing
    (`app.auth.access.accessible_collection_ids`), not the package stack, so
    the data-package note would send an admin chasing a grant that was never
    the mechanism here. They get their own note naming the real route.
    """
    if (row.get("source_type") or "") == "collection":
        return "reached through a collection the person owns or that is shared with them, not a data package grant"
    return "no data package granted to their groups carries this table"


def _table_policy_diagnosis(row: dict, principal: dict) -> dict:
    """The ``policy`` block for one ``table_registry`` row (§10.2)."""
    policy_sql = row.get("access_policy_sql")
    if not policy_sql:
        return {"applies": False, "rows_visible": None, "reason": "ok", "note": None}

    from src.access_policy import (
        PolicyError,
        PolicyIdentityUnresolvable,
        PolicyMappingEmpty,
        policied_relation,
        raise_if_policy_mapping_empty,
    )

    table_id = row["id"]
    try:
        relation = policied_relation(table_id, principal)
    except PolicyIdentityUnresolvable as exc:
        return {"applies": True, "rows_visible": None, "reason": "identity_unresolvable", "note": str(exc)}
    except PolicyError:
        return _policy_error_diagnosis(table_id, stage="resolve")

    # §15.1 — an empty (or never-synced) policy_mapping dependency only
    # matters for a persona actually reading THROUGH the policy; the admin
    # bypass (§12) reads unfiltered, so it is irrelevant to what they see.
    # The protected table is named to the shared helper so its policy's own
    # mandatory ``FROM <itself>`` is not read as an empty mapping dependency
    # when this table is ALSO marked ``policy_mapping=True`` and merely has
    # no rows yet -- that is an ``empty_slice``, not a broken mapping
    # (#1979, review follow-up).
    if relation.policied:
        try:
            raise_if_policy_mapping_empty(policy_sql, table_id=table_id, table_name=row.get("name"))
        except PolicyMappingEmpty as exc:
            return {"applies": True, "rows_visible": None, "reason": "mapping_empty", "note": str(exc)}

    if (row.get("query_mode") or "local") == "remote":
        # A live COUNT(*) through the policy would run a real BigQuery
        # scan on every effective-access page load — the same cost
        # `agnes-conventions/command-ux.md` already guards against
        # elsewhere. Local/materialized/server_only tables get a real
        # count below; a remote one gets an explicit skip note instead of
        # a silent (and possibly misleading) `rows_visible: 0`.
        return {
            "applies": True,
            "rows_visible": None,
            "reason": "ok",
            "note": "row count skipped for a remote (BigQuery) table to avoid a live scan",
        }

    from src.source_access.stored_results import materialized_withheld

    if materialized_withheld(row):
        return {
            "applies": True,
            "rows_visible": None,
            "reason": "ok",
            "note": (
                "row count withheld: this table is a stored copy read as the service account from BigQuery "
                "tables that now read as each person"
            ),
        }

    try:
        rows_visible = _count_through_relation(relation)
    except PolicyError:
        return _policy_error_diagnosis(table_id, stage="execute")

    reason = "empty_slice" if (relation.policied and rows_visible == 0) else "ok"
    return {"applies": True, "rows_visible": rows_visible, "reason": reason, "note": None}


def table_policy_diagnosis(row: dict, principal: dict) -> dict:
    """Public wrapper over :func:`_table_policy_diagnosis` (§10.2) for
    callers outside this module.

    Reused by the agent builder's shared-agent disclosure (design doc §12):
    an agent surface bound to the OWNER's identity — a Slack channel bound
    to the agent, a scheduled run — answers with the owner's slice
    regardless of who is actually asking, so the same self-audit machinery
    this module already trusts is what tells the owner, on their own
    agent's page, what that slice looks like.
    """
    return _table_policy_diagnosis(row, principal)


def _policy_error_diagnosis(table_id: str, *, stage: str) -> dict:
    return {
        "applies": True,
        "rows_visible": None,
        "reason": "policy_error",
        "note": f"access policy for table {table_id!r} failed to {stage}",
    }


def _count_through_relation(relation) -> int:
    """Live ``COUNT(*)`` through a resolved ``PoliciedRelation`` (§10.2) —
    the same pattern ``app/api/admin.py``'s policy-preview endpoint and
    ``src.access_policy.effective_schema`` already use: wrap the relation's
    own SELECT in an outer COUNT, bound with its own params, against the
    analytics connection every registered table's master view lives on.
    """
    from src.access_policy import PolicyError, catalog_relation_sql
    from src.db import get_analytics_db_readonly

    conn = get_analytics_db_readonly()
    try:
        try:
            return conn.execute(
                f"SELECT COUNT(*) FROM ({catalog_relation_sql(relation)}) AS __agnes_effective_access_count__",
                relation.params,
            ).fetchone()[0]
        except Exception as exc:
            raise PolicyError(relation.table_id) from exc
    finally:
        conn.close()


@router.get(
    "/users/{user_id}/effective-access",
    response_model=EffectiveAccessResponse,
)
def user_effective_access(
    user_id: str,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
    scope: ReadScope = Depends(get_management_scope),
):
    """List resources the user effectively has access to, with which group
    grants each one. ``is_admin`` reflects the real Admin-group check but
    no longer short-circuits the response — admins get the same explicit
    grant breakdown as everyone else, so the admin viewing a target user
    can see precisely what's been granted via which group rather than a
    flat "Full access" pill that hides the wiring.

    Note: actual authorization at runtime still gives Admin-group members
    god-mode (see ``app.auth.access.is_user_admin``); this endpoint is a
    debugging/audit view of the explicit grant graph, not the enforcement
    surface. ``tables`` (§10.2) is the exception — it reports what the
    TARGET user ``user_id`` (not the calling admin) actually sees through
    any access policy, since that is precisely the "X says Agnes shows her
    nothing" question this field exists to answer in one page load.
    """
    target = users_repo().get_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")

    target_principal = {"id": target["id"], "email": target.get("email")}
    # The admin surface reports the tables the target CANNOT read too — see
    # `_table_access_diagnoses`. `/api/me/effective-access` below stays
    # positive-only on purpose.
    tables = _table_access_diagnoses(target_principal, conn, include_unreachable=True)

    # Compose the effective-access view from the factory-backed repos so the
    # endpoint stays backend-agnostic. `grants_reaching_user` is the shared
    # resolution path — the same rule `/access-overview` labels its rows by —
    # so this surface and the Access page cannot answer "who reaches this"
    # two different ways (#2254). It also removes the membership short-circuit
    # that stood here: an everyone-scoped grant reaches an account in no group
    # at all, and returning early answered `items: []` for exactly that
    # account.
    grants_rows = grants_reaching_user(user_id)

    # Resolve display names once for the types actually granted, then sort by
    # NAME rather than id — an id sort is alphabetical over opaque keys, which
    # is no order at all to a reader.
    display = _resource_display_index({gr["resource_type"] for gr in grants_rows}, scope)

    grouped: dict[tuple[str, str], EffectiveAccessItem] = {}
    for gr in sorted(
        grants_rows,
        key=lambda r: (
            r["resource_type"],
            (display.get((r["resource_type"], r["resource_id"])) or {}).get("name") or r["resource_id"],
            r["audience_name"],
        ),
    ):
        rt, rid = gr["resource_type"], gr["resource_id"]
        key = (rt, rid)
        if key not in grouped:
            shown = display.get(key)
            grouped[key] = EffectiveAccessItem(
                resource_type=rt,
                resource_id=rid,
                via_groups=[],
                name=(shown or {}).get("name") or rid,
                href=(shown or {}).get("href"),
                unresolved=shown is None,
            )
        grouped[key].via_groups.append(_via(gr))

    return EffectiveAccessResponse(
        is_admin=is_user_admin(user_id),
        items=list(grouped.values()),
        tables=tables,
    )


class LibraryPreviewItem(BaseModel):
    """One row of a person's Library, as the Simulate lens previews it."""

    id: str
    name: str
    # The wire enum ('required' | 'available') — the UI translates to the
    # human tier words (Automatic / Optional), same as everywhere else.
    requirement: str
    in_stack: bool
    # True iff `agnes pull` keeps a local copy (always for required; for
    # available only once subscribed) — the delivery half of the answer.
    materialized: bool
    # The analyst page for the row, when a slug exists to link to.
    href: str | None = None


class LibraryPreviewSection(BaseModel):
    kind: str
    label: str
    items: list[LibraryPreviewItem]


class LibraryPreviewResponse(BaseModel):
    # 'auto' (every grant is a membership) or 'classic' (available grants
    # need a subscription) — the UI words the not-in-stack state off this.
    mode: str
    sections: list[LibraryPreviewSection]


@router.get(
    "/users/{user_id}/library-preview",
    response_model=LibraryPreviewResponse,
)
async def user_library_preview(
    user_id: str,
    user: dict = Depends(require_admin),
):
    """What the person's Library actually shows — the RESULT, where
    /effective-access is the why.

    Every section is computed by the SAME projection the /library page
    renders that person's shared bands from — ``StackResolver.browse`` for
    the two governed kinds, ``app.services.library_grants`` for the two the
    resolver does not serve. Deliberately NOT ``browse_admin``, and never a
    private re-derivation from the grant rows, so this preview cannot drift
    from the page it claims to predict (the Library's contract is no admin
    god-mode, and that applies to a preview OF a person just as it does to
    the person themselves).

    Covers every GRANTED kind the Library lists: data packages, curated
    marketplace plugins, recipes, memory domains — in the Library's own
    reading order, so the panel looks like the page. It used to iterate the
    two governed kinds alone, which meant "I can see it in admin but they
    cannot see it in their Library" got a real answer about a data package
    and silence about a plugin.

    Deliberately NOT here: what the person INSTALLED for themselves from the
    community store, and anything they authored. Those are theirs, not an
    admin's grant, and this lens answers what the grants do.
    """
    from app.instance_config import get_stack_auto_membership
    from app.services.library_grants import granted_plugins, granted_recipes
    from app.services.stack_resolver import StackResolver
    from src.repositories import data_packages_repo, memory_domains_repo

    if not users_repo().get_by_id(user_id):
        raise HTTPException(status_code=404, detail="User not found")

    resolver = StackResolver()
    slugs = {
        ResourceType.DATA_PACKAGE: {r["id"]: r.get("slug") for r in data_packages_repo().list(limit=100000)},
        ResourceType.MEMORY_DOMAIN: {r["id"]: r.get("slug") for r in memory_domains_repo().list(limit=100000)},
    }
    href_base = {
        ResourceType.DATA_PACKAGE: "/catalog/p/",
        ResourceType.MEMORY_DOMAIN: "/memory/d/",
    }

    def _governed_items(rt: ResourceType) -> list[LibraryPreviewItem]:
        """A kind ``StackResolver`` serves — packages and memory domains."""
        return [
            LibraryPreviewItem(
                id=e.id,
                name=e.name,
                requirement=e.requirement or "available",
                in_stack=bool(e.in_stack),
                materialized=bool(e.materialized),
                href=(href_base[rt] + slugs[rt][e.id]) if slugs[rt].get(e.id) else None,
            )
            for e in sorted(resolver.browse(user_id, rt), key=lambda e: (e.name or "").lower())
        ]

    def _granted_items(fetch) -> list[LibraryPreviewItem]:
        """A kind the resolver refuses — plugins and recipes, resolved by the
        one definition the /library page renders them from."""
        return [
            LibraryPreviewItem(
                id=g.id,
                name=g.name,
                requirement=g.requirement,
                in_stack=g.in_stack,
                materialized=g.materialized,
                href=g.href,
            )
            for g in sorted(fetch(user_id), key=lambda g: (g.name or "").lower())
        ]

    # The Library's own reading order (`_SECTION_ORDER` in app/web/router.py),
    # minus the kinds that are not grants: this pane predicts a page, so it
    # lists the bands in the order that page lists them.
    bands = [
        (ResourceType.DATA_PACKAGE.value, "Data packages", lambda: _governed_items(ResourceType.DATA_PACKAGE)),
        (ResourceType.MARKETPLACE_PLUGIN.value, "Plugins", lambda: _granted_items(granted_plugins)),
        (ResourceType.RECIPE.value, "Recipes", lambda: _granted_items(granted_recipes)),
        (ResourceType.MEMORY_DOMAIN.value, "Memory", lambda: _governed_items(ResourceType.MEMORY_DOMAIN)),
    ]

    sections: list[LibraryPreviewSection] = []
    for kind, label, build in bands:
        try:
            items = build()
        except Exception as e:  # noqa: BLE001 - one unreadable kind, not a dead pane
            # The panel is all-or-nothing on the client (a failed fetch renders
            # no panel at all), so letting one kind's read failure become a 500
            # would hide the answers that DID resolve. Logged, never silent.
            logger.warning("library-preview: could not resolve %s for %s: %s", kind, user_id, e)
            continue
        if items:
            sections.append(LibraryPreviewSection(kind=kind, label=label, items=items))

    return LibraryPreviewResponse(
        mode="auto" if get_stack_auto_membership() else "classic",
        sections=sections,
    )


# ---------------------------------------------------------------------------
# Self-service: /api/me/effective-access — non-admin can view their own.
# ---------------------------------------------------------------------------

# Separate router so it bypasses the admin gate. Mounted at /api/me/...
me_router = APIRouter(prefix="/api/me", tags=["me"])


@me_router.get(
    "/effective-access",
    response_model=EffectiveAccessResponse,
)
def my_effective_access(
    table: str | None = Query(
        default=None,
        description=(
            "Registered table id or name. When the caller cannot read it but a data package already "
            "granted to them carries it, `table_stack_hint` names that package."
        ),
    ),
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
    scope: ReadScope = Depends(get_read_scope),
):
    """Same payload as /api/admin/users/{id}/effective-access but scoped to
    the calling user. Drives the /settings/profile page's read-only access summary —
    so non-admin callers can self-audit without elevation. Admins get the
    same explicit grant breakdown as everyone else (no short-circuit) so
    the profile page audits the actual grant graph; runtime authorization
    still gives Admin god-mode regardless of this list.

    ``tables`` (§10.2) resolves the policy diagnosis against the FULL
    ``user`` principal from ``get_current_user`` — including
    ``credential_surface`` when the caller authenticated with a PAT — so a
    ``surface='stack'`` admin token (the ``agnes init`` default) audits
    itself as filtered, exactly like a live ``agnes query`` call with that
    same token would be (§12: "policies follow the credential surface").

    ``table`` asks the one question the positive-only ``tables`` list cannot
    answer: "I cannot read this table — is it one subscription away?". When
    the caller cannot read it but a data package already granted to them
    carries it and is not in their stack, ``table_stack_hint`` names those
    packages. Every other case leaves it null — the table does not exist, no
    package granted to the caller carries it, the caller already reads it, or
    the instance runs auto-membership — so a table the caller is not entitled
    to answers exactly like one that does not exist.
    """
    # A RESTRICTED principal answers this itself rather than being indexed.
    # `get_current_user` returns `AgentPrincipal` / `SessionPrincipal` /
    # `DataAppViewerPrincipal` unchanged (`app/auth/dependencies.py`), and
    # they are frozen dataclasses with no `__getitem__` — so `user["id"]`
    # below raised `TypeError` and this self-scoped read 500'd for every one
    # of them. A caller asking about its own authority is exactly who must
    # not get an error here: `server_info` turns any non-200 into an ABSENT
    # `is_admin`, which reads as "could not tell" when the truthful answer
    # is a definite no.
    #
    # `is_admin: False` is that truthful answer and not a convenience:
    # `AgentPrincipal`'s own docstring states it never takes the Admin
    # god-mode short-circuit, and the same holds for the other two.
    #
    # `items` and `tables` diverge here, and the difference is which
    # authority each one describes. `items` is the legacy per-group
    # `resource_grants` breakdown — the OWNER's grant graph, which a
    # restricted principal does not hold: its authority is an intersection
    # rebuilt live per request, so replaying the owner's rows would
    # overstate it. `tables` is resolved by `_table_access_diagnoses`
    # through `get_accessible_tables`, which already branches on
    # `PRINCIPAL_TYPES` and answers from the principal's OWN intersection
    # (plus the internal-table carve-out for the kinds that opt in) — so
    # running it is what makes this reply match the scoped catalog.
    # Emptying it instead understated the principal's access, and
    # `effective_access` reads a missing entry as `granted: false`, which
    # turns an understatement into a wrong answer: exactly the collapse
    # this PR exists to remove (Devin review on #2102).
    from app.auth.session_principal import PRINCIPAL_TYPES

    if isinstance(user, PRINCIPAL_TYPES):
        return EffectiveAccessResponse(
            is_admin=False,
            tables=_table_access_diagnoses(user, conn),
            items=[],
        )

    user_id = user["id"]
    # Positive-only here, deliberately: a self-audit answers "what do I
    # see", and listing the tables the caller does NOT reach would tell a
    # non-admin the id of every table on the instance.
    tables = _table_access_diagnoses(user, conn)

    # The same shared resolver the admin read uses, for the same two reasons
    # (#2254): a member who is in no group still reaches everything given to
    # everyone, and the audience they reach it through is the scope — not the
    # carrier group they have never been in.
    grants_rows = grants_reaching_user(user_id)

    # Names come only for grants that reach THIS caller (`grants_rows` is
    # already scoped to them), so a name never names something the caller
    # cannot see. An item that no longer resolves keeps the id-only shape.
    granted_file_ids = {
        gr["resource_id"] for gr in grants_rows if gr["resource_type"] == ResourceType.CORPUS_FILE.value
    }
    try:
        granted_files = corpus_files_repo().get_many(list(granted_file_ids)) if granted_file_ids else {}
    except Exception:
        logger.exception("effective-access: corpus-file grant scope lookup failed")
        granted_files = {}
    for granted_file in granted_files.values():
        scope = scope.widened_by_file_grant(granted_file["corpus_id"])
    display = _resource_display_index({gr["resource_type"] for gr in grants_rows}, scope)

    grouped: dict[tuple[str, str], EffectiveAccessItem] = {}
    for gr in sorted(
        grants_rows,
        key=lambda r: (
            r["resource_type"],
            (display.get((r["resource_type"], r["resource_id"])) or {}).get("name") or r["resource_id"],
            r["audience_name"],
        ),
    ):
        rt, rid = gr["resource_type"], gr["resource_id"]
        key = (rt, rid)
        if key not in grouped:
            shown = display.get(key)
            grouped[key] = EffectiveAccessItem(
                resource_type=rt,
                resource_id=rid,
                via_groups=[],
                name=(shown or {}).get("name") or rid,
                href=(shown or {}).get("href"),
                unresolved=shown is None,
            )
        grouped[key].via_groups.append(_via(gr))

    return EffectiveAccessResponse(
        is_admin=is_user_admin(user_id),
        tables=tables,
        items=list(grouped.values()),
        table_stack_hint=_table_stack_hint(user, table, conn),
    )
