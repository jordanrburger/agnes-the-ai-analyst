"""A typed read model for ONE data package — its whole life in reading
order: what is in it, who can use it, who actually has it.

Lifted verbatim (same repository calls, same fallback-on-error behaviour) out
of the Jinja handler ``admin_package_detail`` (``app/web/router.py``), so the
page and ``GET /api/admin/data-packages/{pkg_id}/overview`` render from the
SAME computation and can never drift. The handler renders the Jinja context
from ``build_package_overview(...)``'s pieces; the API route returns it as
``response_model=PackageOverview`` directly.

Field names mirror the template's variable names one level down: ``pkg`` is
``overview.package``, ``preview_ctx``/``group_ctx`` are ``overview.preview``/
``overview.group`` — the handler maps them back onto the template's existing
context keys, so the Jinja template itself needed no change.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Literal, Optional

from pydantic import BaseModel

from src import grant_scopes
from src.sync_state_key import sync_state_row_for_registry_row

logger = logging.getLogger(__name__)


# ── Per-table `query_mode` wording ─────────────────────────────────────────
# `query_mode` is vocabulary the admin meets again in `agnes catalog` and in
# the API, so the system word must survive alongside the plain-language
# label. An unknown mode passes through verbatim on both keys rather than
# being guessed at — a new mode should read as itself until someone words it.
_QUERY_MODE_WORDS: dict[str, tuple[str, str]] = {
    "": ("Synced copy", "local"),
    "local": ("Synced copy", "local"),
    "remote": ("Live query", "remote"),
    "materialized": ("Saved query", "materialized"),
    "server_only": ("Server only", "server_only"),
}


def _mode_words(query_mode: str | None) -> dict[str, str]:
    """``{'label', 'word'}`` for a table's ``query_mode``.

    Kept as a plain dict (not the pydantic ``OverviewTableMode`` below) —
    ``tests/test_web_admin_package_detail.py`` imports this function directly
    from ``app.web.router`` and compares its return value against dict
    literals with ``==``.
    """
    key = (query_mode or "").strip()
    label, word = _QUERY_MODE_WORDS.get(key, (key or "—", key or "—"))
    return {"label": label, "word": word}


# ── Arrival context resolvers ───────────────────────────────────────────────
# The Request-coupled wrappers (`_simulate_preview_ctx` / `_access_group_ctx`
# in app/web/router.py) still parse the query string — `_simulate_preview_ctx`
# also backs `/admin/corporate-memory`, so it stays there. These are the pure
# resolution cores both that module and this one call, so the lookup lives in
# exactly one place.
def resolve_simulate_preview_ctx(user_id: Optional[str]) -> Optional[dict]:
    """Who the admin came here to fix, when arriving from the person lens.

    Resolved to a name plus their groups so the banner can say
    "Jane — Everyone, product-team" rather than echoing a uuid. An unknown or
    garbage id resolves to None — the banner is chrome, never a 500.
    """
    from src.repositories import user_group_members_repo, users_repo

    if not user_id:
        return None
    try:
        person = users_repo().get_by_id(user_id)
    except Exception:  # noqa: BLE001
        person = None
    if not person:
        return None
    try:
        groups = list(user_group_members_repo().list_group_names_for_user(user_id))
    except Exception:  # noqa: BLE001
        groups = []
    return {
        "user_id": user_id,
        "name": person.get("name") or person.get("email") or user_id,
        "groups": [g for g in groups if g],
        "back_href": f"/admin/access?lens=simulate&user={user_id}",
    }


def resolve_access_group_ctx(group_id: Optional[str]) -> Optional[dict]:
    """Which group the admin was reading, when arriving from the group lens.

    Same contract as :func:`resolve_simulate_preview_ctx`: resolved to a name
    so the banner can say "Finance" rather than echoing a uuid, and an
    unknown or garbage id resolves to None so the page renders normally.
    """
    from src.repositories import user_groups_repo

    if not group_id:
        return None
    try:
        group = user_groups_repo().get(group_id)
    except Exception:  # noqa: BLE001
        group = None
    if not group:
        return None
    return {
        "group_id": group_id,
        "name": group.get("name") or group_id,
        "back_href": f"/admin/access?group={group_id}",
    }


# ── Models ───────────────────────────────────────────────────────────────
class OverviewPackage(BaseModel):
    """The package's own standing facts — the subset ``admin_package_detail.
    html`` reads off ``pkg.*`` (verified by grepping the template)."""

    id: str
    slug: Optional[str] = None
    name: str
    description: Optional[str] = None
    status: str
    category: Optional[str] = None
    owner_name: Optional[str] = None


class OverviewTableMode(BaseModel):
    label: str
    word: str


class OverviewTable(BaseModel):
    id: str
    name: str
    bucket: Optional[str] = None
    source_type: Optional[str] = None
    mode: OverviewTableMode
    last_sync: Optional[str] = None
    age_minutes: Optional[int] = None
    status: Optional[str] = None
    missing: bool


class OverviewShare(BaseModel):
    grant_id: str
    group_id: str
    group_name: str
    requirement: Literal["available", "required"]
    member_count: int
    is_everyone: bool


class OverviewDelivery(BaseModel):
    auto_people: int
    pulled: int
    stale: int
    # A count, not a bool — `len(optional - auto)` in the handler.
    optional_only: int
    cutoff_days: int
    withheld: Optional[Literal["hidden", "undeliverable"]] = None
    withheld_status: Optional[str] = None
    nothing_to_deliver: bool


class OverviewPreview(BaseModel):
    """``?from=simulate&user=<id>`` — mirrors :func:`resolve_simulate_preview_ctx`'s
    return dict."""

    user_id: str
    name: str
    groups: list[str]
    back_href: str


class OverviewGroup(BaseModel):
    """``?from=access&group=<id>`` — mirrors :func:`resolve_access_group_ctx`'s
    return dict."""

    group_id: str
    name: str
    back_href: str


class PackageOverview(BaseModel):
    package: OverviewPackage
    tables: list[OverviewTable]
    source_types: list[str]
    sharing: list[OverviewShare]
    delivery: OverviewDelivery
    preview: Optional[OverviewPreview] = None
    group: Optional[OverviewGroup] = None
    newest_sync: Optional[str] = None
    newest_sync_age_minutes: Optional[int] = None


def build_package_overview(
    package_id: str,
    *,
    came_from: Optional[str] = None,
    preview_user: Optional[str] = None,
    group_id: Optional[str] = None,
) -> Optional[PackageOverview]:
    """ONE package, end to end — what is in it, who can use it, who has it.

    ``came_from`` / ``preview_user`` / ``group_id`` are the already-parsed
    equivalent of the Jinja route's ``?from=simulate&user=`` /
    ``?from=access&group=`` query string — the Jinja handler reads them off
    ``request.query_params`` (see ``_simulate_preview_ctx`` /
    ``_access_group_ctx`` in ``app/web/router.py``) and the typed API route
    reads them off its own declared query parameters; both call this
    function with the resolved strings so the lookup happens exactly once.

    Everything here rides EXISTING repositories — this function adds no repo
    method, so there is no DuckDB↔Postgres parity sibling to write.

    Returns ``None`` when ``package_id`` does not resolve to a live package —
    the caller turns that into its own 404.
    """
    from app.services.stack_resolver import HIDDEN_STATUSES, UNDELIVERABLE_STATUSES
    from src.repositories import (
        data_packages_repo,
        resource_grants_repo,
        sync_state_repo,
        table_registry_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    pkg_repo = data_packages_repo()
    pkg = pkg_repo.get(package_id)
    if pkg is None:
        return None

    now = datetime.now(UTC)

    def _aware(ts):
        """Timestamps come back naive from DuckDB and aware from Postgres;
        comparing the two raises. Normalise to UTC at every read."""
        if ts is None:
            return None
        return ts.replace(tzinfo=UTC) if ts.tzinfo is None else ts

    # ── What is in it ────────────────────────────────────────────────────
    # `list_tables` returns only (id, name) — the registry row carries the
    # bucket / mode / source the page needs, so join rather than widening a
    # repository method (and its _pg sibling) for one caller.
    member_ids = [t["id"] for t in pkg_repo.list_tables(package_id)]
    try:
        registry = {t["id"]: t for t in table_registry_repo().list_all()}
    except Exception as e:  # noqa: BLE001 — an unreadable registry is an empty list, not a 500
        logger.warning("package overview: could not read the table registry: %s", e)
        registry = {}
    try:
        states = {s["table_id"]: s for s in sync_state_repo().get_all_states()}
    except Exception:  # noqa: BLE001
        states = {}

    tables: list[OverviewTable] = []
    newest_sync = None
    for tid in member_ids:
        row = registry.get(tid)
        if row is None:
            # Registered in the junction but gone from the registry. Show it
            # rather than dropping it silently — a member the admin cannot see
            # is a member they cannot remove.
            tables.append(
                OverviewTable(
                    id=tid,
                    name=tid,
                    missing=True,
                    mode=OverviewTableMode(**_mode_words(None)),
                )
            )
            continue
        st = sync_state_row_for_registry_row(row, states) or {}  # #2606
        last = _aware(st.get("last_sync"))
        if last is not None and (newest_sync is None or last > newest_sync):
            newest_sync = last
        tables.append(
            OverviewTable(
                id=tid,
                name=row.get("name") or tid,
                bucket=row.get("bucket") or "",
                source_type=row.get("source_type") or "",
                mode=OverviewTableMode(**_mode_words(row.get("query_mode"))),
                last_sync=last.isoformat() if last else None,
                age_minutes=int((now - last).total_seconds() // 60) if last else None,
                status=st.get("status") or "",
                missing=False,
            )
        )
    tables.sort(key=lambda t: t.name)
    source_types = sorted({t.source_type for t in tables if t.source_type})

    # ── Who can use it ───────────────────────────────────────────────────
    groups_by_id: dict[str, dict] = {}
    sharing: list[OverviewShare] = []
    try:
        members_repo = user_group_members_repo()
        for grp in user_groups_repo().list_all():
            is_everyone = bool(grp.get("is_system")) and grp["name"] == "Everyone"
            entry = {
                "id": grp["id"],
                "name": grp["name"],
                "is_system": bool(grp.get("is_system")),
                "is_everyone": is_everyone,
                "member_count": members_repo.count_members(grp["id"]),
            }
            groups_by_id[grp["id"]] = entry
        for g in resource_grants_repo().list_all(resource_type="data_package"):
            if g["resource_id"] != package_id:
                continue
            grp = groups_by_id.get(g["group_id"], {})
            # Whether THIS grant reaches every account is the grant's own
            # `scope` on Postgres: an unscoped grant held by the Everyone
            # group reaches only that group's members. The frozen DuckDB
            # ladder has no `scope` column and spells an everyone-grant as a
            # grant held by the carrier group, so it keeps the group test.
            reaches_all = grant_scopes.is_everyone(g) if "scope" in g else grp.get("is_everyone", False)
            sharing.append(
                OverviewShare(
                    grant_id=g["id"],
                    group_id=g["group_id"],
                    group_name=g.get("group_name") or grp.get("name") or g["group_id"],
                    # 'available' | 'required' on the wire; Optional | Automatic
                    # on the page — what each one DOES to a workspace.
                    requirement=g.get("requirement") or "available",
                    member_count=grp.get("member_count", 0),
                    is_everyone=reaches_all,
                )
            )
    except Exception as e:  # noqa: BLE001
        logger.warning("package overview: could not read sharing state: %s", e)
    sharing.sort(key=lambda s: (not s.is_everyone, s.group_name))

    # ── Who actually has it ──────────────────────────────────────────────
    # Automatic grants are the ones that land WITHOUT the analyst doing
    # anything, so they are the population whose delivery we can assert.
    # Optional grants only make the package offerable — counting those as
    # "reached" would overstate it, which is the exact confusion this panel
    # exists to end.
    delivery = OverviewDelivery(
        auto_people=0, pulled=0, stale=0, optional_only=0, cutoff_days=7, nothing_to_deliver=False
    )
    try:
        users_by_id = {u["id"]: u for u in users_repo().list_all() if u.get("active", True)}
        members_repo = user_group_members_repo()

        def _people(shares: list[OverviewShare]) -> set[str]:
            """User ids reached by a set of grants. An everyone-scoped grant
            reaches the whole active roster whatever the carrier group's
            junction rows say; any other grant reaches its group's members."""
            reached: set[str] = set()
            for gid in {s.group_id for s in shares if not s.is_everyone}:
                try:
                    reached.update(m["id"] for m in members_repo.list_members_for_group(gid))
                except Exception:  # noqa: BLE001
                    pass
            if any(s.is_everyone for s in shares):
                reached.update(users_by_id.keys())
            return reached & users_by_id.keys()

        auto = _people([s for s in sharing if s.requirement == "required"])
        optional = _people([s for s in sharing if s.requirement != "required"])
        cutoff = now - timedelta(days=delivery.cutoff_days)
        pulled = sum(
            1
            for uid in auto
            if (_aware(users_by_id[uid].get("last_pull_at")) or now - timedelta(days=3650)) >= cutoff
        )
        delivery = OverviewDelivery(
            auto_people=len(auto),
            pulled=pulled,
            stale=len(auto) - pulled,
            optional_only=len(optional - auto),
            cutoff_days=7,
            nothing_to_deliver=False,
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("package overview: could not compute delivery state: %s", e)

    # A lifecycle status can VETO everything the counts above just said. Since
    # v114 `draft` really is hidden from analysts and `coming-soon` really is
    # undeliverable (app/services/stack_resolver.py), so "3 people get this
    # automatically" is true of the grants and false of the world. The page
    # has to say which, or it re-tells the lie the gate was added to end.
    _pkg_status = (pkg.get("status") or "prod").strip()
    if _pkg_status in HIDDEN_STATUSES:
        delivery.withheld = "hidden"
    elif _pkg_status in UNDELIVERABLE_STATUSES:
        delivery.withheld = "undeliverable"
    else:
        delivery.withheld = None
    delivery.withheld_status = _pkg_status if delivery.withheld else None

    # A second veto, and the one the audit caught: the panel reported
    # "N has not pulled since — shared, not yet delivered" while the manifest
    # was empty, because the manifest is built from `sync_state`
    # (app/api/sync.py) and no table in the package had ever synced. There
    # was nothing to pull, so blaming the analyst for not pulling is exactly
    # backwards. The real blocker rendered as a grey "never synced" fact in
    # the sidebar while the loud strips were reserved for other states.
    delivery.nothing_to_deliver = bool(member_ids) and newest_sync is None

    # ── Arrival context (?from=simulate&user= / ?from=access&group=) ─────
    preview: Optional[OverviewPreview] = None
    group_ctx: Optional[OverviewGroup] = None
    if came_from == "simulate":
        raw_preview = resolve_simulate_preview_ctx(preview_user)
        preview = OverviewPreview(**raw_preview) if raw_preview else None
    elif came_from == "access":
        raw_group = resolve_access_group_ctx(group_id)
        group_ctx = OverviewGroup(**raw_group) if raw_group else None

    return PackageOverview(
        package=OverviewPackage(
            id=pkg["id"],
            slug=pkg.get("slug"),
            name=pkg["name"],
            description=pkg.get("description"),
            status=pkg.get("status") or "prod",
            category=pkg.get("category"),
            owner_name=pkg.get("owner_name"),
        ),
        tables=tables,
        source_types=source_types,
        sharing=sharing,
        delivery=delivery,
        preview=preview,
        group=group_ctx,
        newest_sync=newest_sync.isoformat() if newest_sync else None,
        newest_sync_age_minutes=(int((now - newest_sync).total_seconds() // 60) if newest_sync else None),
    )
