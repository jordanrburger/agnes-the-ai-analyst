"""The admin inventory ``/admin/data-packages`` renders — every Data Package and
Memory Domain on the instance, regardless of the admin's own grants.

One computation, two readers: the Jinja handler ``admin_data_packages``
(``app/web/router.py``) renders its cards from :func:`collect_inventory`, and
``GET /api/admin/data-packages/overview`` returns :func:`build_data_packages_overview`
— the same collection shaped as a typed model for the React page. Neither
surface can drift from the other because neither computes anything itself.

The body was lifted verbatim out of the Jinja handler: the same repository
calls, the same ``browse_admin`` calls, the same warn-and-continue fallbacks
and the same ordering. It adds no repository method, so there is no
DuckDB↔Postgres sibling to write.

The model names carry an ``Inventory`` prefix because the package DETAIL read
model (``app.services.package_overview``) already owns ``OverviewPackage``,
``OverviewShare`` and ``OverviewTable`` in the OpenAPI schema namespace.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel

logger = logging.getLogger(__name__)


# ── Displayed descriptions ─────────────────────────────────────────────────
#
# A package or domain without an admin-authored description renders a
# generated sentence rather than a half-empty row. The router's card adapters
# (`_data_package_entry_dict`, `_memory_domain_entry_dict`) and this model both
# read these, so the Jinja card and the JSON row carry the same text.


def package_description(description: str | None, table_count: int) -> str:
    return description or (
        f"{table_count} table{'s' if table_count != 1 else ''}. "
        f"Keep a local copy so `agnes pull` syncs the data to your workspace."
    )


def domain_description(description: str | None, name: str) -> str:
    return description or f"Curated knowledge for the {name} domain."


# ── The typed model ────────────────────────────────────────────────────────


class InventoryShare(BaseModel):
    grant_id: str
    group_id: str
    group_name: str
    # 'available' | 'required' in the API; the page words them Optional /
    # Automatic — what each one DOES.
    requirement: Literal["required", "available"]


class InventoryPackage(BaseModel):
    id: str
    name: str
    # The text the row shows — the admin's description, or the generated
    # fallback (`package_description`). Never empty.
    description: str
    category: str | None = None
    table_count: int
    source_types: list[str]
    drilldown_url: str
    sharing: list[InventoryShare]


class InventoryDomain(BaseModel):
    id: str
    name: str
    # As on a package: the admin's text or `domain_description`'s fallback.
    description: str
    items_count: int
    required_count: int
    drilldown_url: str
    sharing: list[InventoryShare]


class InventoryTable(BaseModel):
    id: str
    name: str


class DataPackagesOverview(BaseModel):
    packages: list[InventoryPackage]  # sorted by name
    domains: list[InventoryDomain]  # sorted by name
    unpackaged_tables: list[InventoryTable]  # sorted by name


# ── The collection ─────────────────────────────────────────────────────────


@dataclass
class Inventory:
    """Everything the page reads, before either surface shapes it.

    ``pkg_entries`` / ``domain_entries`` are the resolver's ``ResourceEntry``
    rows, kept as-is so the Jinja handler can still pass them through its card
    adapters; the rest are the per-id facts both surfaces render."""

    pkg_entries: list[Any] = field(default_factory=list)
    domain_entries: list[Any] = field(default_factory=list)
    pkg_meta: dict[str, dict] = field(default_factory=dict)
    dom_meta: dict[str, dict] = field(default_factory=dict)
    pkg_sharing: dict[str, list[dict]] = field(default_factory=dict)
    dom_sharing: dict[str, list[dict]] = field(default_factory=dict)
    unpackaged_tables: list[dict] = field(default_factory=list)

    def package_drilldown(self, pkg_id: str) -> str:
        # The package's OWN admin page, not the analyst-facing
        # /catalog/p/<slug>. This row is the admin's index of packages; its
        # drilldown used to leave the admin area entirely, so "what is in
        # Revenue, and who gets it" was answered by a read-only page written
        # for a different reader. `View as analyst` on the detail page keeps
        # the catalog view one click away, which is the right depth for "how
        # does this look to them".
        return f"/admin/data-packages/{pkg_id}"

    def domain_drilldown(self, domain_id: str) -> str:
        slug = self.dom_meta.get(domain_id, {}).get("slug")
        return f"/memory/d/{slug}" if slug else f"/corporate-memory#{domain_id}"


def collect_inventory(conn, user: dict) -> Inventory:
    """Read every package, domain, grant and distributable table once."""
    from app.resource_types import ResourceType
    from app.services.stack_resolver import StackResolver
    from src.repositories import (
        data_packages_repo,
        memory_domains_repo,
        resource_grants_repo,
        table_registry_repo,
    )

    resolver = StackResolver(conn)
    pkg_repo = data_packages_repo()
    domains_repo = memory_domains_repo()
    inv = Inventory()

    # `list_tables` returns only (id, name) — the source type lives on the
    # registry row, so join it here rather than widening a repository method
    # (and its _pg sibling) for one caller, exactly as the detail handler
    # does. Without the join the source-type tags this page renders were
    # silently always empty: every `t.get("source_type")` read a key the
    # junction query never selects.
    registry_types: dict[str, str] = {}
    try:
        registry_types = {t["id"]: (t.get("source_type") or "") for t in table_registry_repo().list_all()}
    except Exception as e:  # noqa: BLE001
        logger.warning("admin data-packages: could not read the table registry: %s", e)

    # Every read below takes `browse_admin`'s own 100000-row limit: the rows
    # are joined to its entries by id, so a smaller default here (`list()`
    # caps at 200) silently rendered every later package as empty.
    try:
        for pkg in pkg_repo.list(limit=100000):
            tables = pkg_repo.list_tables(pkg["id"])
            source_types = sorted({registry_types.get(t["id"], "") for t in tables} - {""})
            inv.pkg_meta[pkg["id"]] = {
                "table_count": len(tables),
                "source_types": source_types,
            }
    except Exception as e:  # noqa: BLE001
        logger.warning("admin data-packages: could not enumerate data_packages: %s", e)

    inv.pkg_entries = sorted(
        resolver.browse_admin(user["id"], ResourceType.DATA_PACKAGE),
        key=lambda e: e.name or "",
    )

    try:
        # One grouped query for the two numbers — `list_items_of_domain` loads
        # every item's body, which scaled the page with the knowledge base.
        counts = domains_repo.count_items_by_domain()
        for d in domains_repo.list(limit=100000):
            items, required = counts.get(d["id"], (0, 0))
            inv.dom_meta[d["id"]] = {
                "items_count": items,
                "required_count": required,
                "slug": d["slug"],
            }
    except Exception as e:  # noqa: BLE001
        logger.warning("admin data-packages: could not enumerate memory_domains: %s", e)

    inv.domain_entries = sorted(
        resolver.browse_admin(user["id"], ResourceType.MEMORY_DOMAIN),
        key=lambda e: e.name or "",
    )

    # ── Sharing state, per package — who can use it, at which tier. ──
    # The grant matrix on a group's detail page stays the canonical editor;
    # this page adds the OTHER direction ("who can use Revenue?"), which
    # previously had no answer anywhere in the product. Same rows, same API
    # (/api/admin/grants) — rendered from the package's side.
    #
    # Read-only here. The row states WHO can use each package and stops —
    # editing sharing from an index row meant a grant could be written from
    # a surface that shows none of its consequences (how many people that
    # actually reaches, whether any of them have pulled). The package's own
    # page owns the edit, next to the delivery read-out that answers for it.
    try:
        for rt, sink in (("data_package", inv.pkg_sharing), ("memory_domain", inv.dom_sharing)):
            for g in resource_grants_repo().list_all(resource_type=rt):
                sink.setdefault(g["resource_id"], []).append(
                    {
                        "grant_id": g["id"],
                        "group_id": g["group_id"],
                        "group_name": g.get("group_name") or g["group_id"],
                        "requirement": g.get("requirement") or "available",
                    }
                )
    except Exception as e:  # noqa: BLE001
        logger.warning("admin data-packages: could not enumerate sharing state: %s", e)

    # ── The unpackaged tray — distributable tables no analyst can pull. ──
    # Same fold as the /admin gap card: blank query_mode reads as local,
    # `remote` rows are excluded (they answer server-side without a package).
    # `internal` rows are packageable now (they carry the seeded `agnes-usage`
    # package) but their query_mode is `internal`, so this distribution-shaped
    # tray still passes over them — there is no parquet to pull.
    try:
        packaged_ids: set[str] = set()
        for ids in pkg_repo.list_member_ids_bulk().values():
            packaged_ids.update(ids)
        for t in table_registry_repo().list_all():
            if (t.get("query_mode") or "") not in ("", "local", "materialized"):
                continue
            if t["id"] not in packaged_ids:
                inv.unpackaged_tables.append({"id": t["id"], "name": t.get("name") or t["id"]})
        inv.unpackaged_tables.sort(key=lambda t: t["name"])
    except Exception as e:  # noqa: BLE001
        logger.warning("admin data-packages: could not enumerate unpackaged tables: %s", e)

    return inv


def build_data_packages_overview(conn, user: dict) -> DataPackagesOverview:
    """The inventory as the typed model ``GET /api/admin/data-packages/overview``
    returns."""
    inv = collect_inventory(conn, user)

    def _pkg(e) -> InventoryPackage:
        meta = inv.pkg_meta.get(e.id, {})
        table_count = meta.get("table_count", 0)
        return InventoryPackage(
            id=e.id,
            name=e.name or "",
            description=package_description(e.description, table_count),
            category=getattr(e, "category", None),
            table_count=table_count,
            source_types=meta.get("source_types", []),
            drilldown_url=inv.package_drilldown(e.id),
            sharing=[InventoryShare(**s) for s in inv.pkg_sharing.get(e.id, [])],
        )

    def _domain(e) -> InventoryDomain:
        meta = inv.dom_meta.get(e.id, {})
        return InventoryDomain(
            id=e.id,
            name=e.name or "",
            description=domain_description(e.description, e.name),
            items_count=meta.get("items_count", 0),
            required_count=meta.get("required_count", 0),
            drilldown_url=inv.domain_drilldown(e.id),
            sharing=[InventoryShare(**s) for s in inv.dom_sharing.get(e.id, [])],
        )

    return DataPackagesOverview(
        packages=[_pkg(e) for e in inv.pkg_entries],
        domains=[_domain(e) for e in inv.domain_entries],
        unpackaged_tables=[InventoryTable(**t) for t in inv.unpackaged_tables],
    )
