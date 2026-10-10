"""Which data package(s) a hosted app declares it is built on.

The value lives in the Postgres-only ``data_apps.data_package_ids`` column
(A3 PG-first ratchet: Alembic revision ``0123_data_apps_data_package_ids``,
no ``src/db.py`` step) — see that migration's docstring for the full
reasoning. A DuckDB-backed row simply lacks the key, and
:func:`declared_package_ids_of` reads that as ``[]`` — the ONE place that
default is spelled out, shared by the API serializer, the MCP tools and the
sharing guardrail so they can never disagree about what an absent column
means.

This is DECLARATIVE METADATA, not an enforcement boundary (issue #2554):
nothing prevents an app's own code from reading beyond the packages it
declares here, and narrowing the app's service token to only the declared
packages is explicitly out of scope. It exists so a caller can learn what an
app is built on without opening its source and guessing from the SQL.

Every reader of this value must return the IDs ONLY, never expand them into
package names, descriptions or table lists — see
``app/api/data_apps.py::_serialize`` and the module docstring on the
migration for why.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def broad_share_risk(package_ids: list[str], data_identity: str, group_ids: list[str]) -> bool:
    """True when this combination is the exact state ``_guard_data_app_
    broad_share`` (``app/api/sharing.py``) exists to gate: a BROAD share
    (non-empty ``group_ids``) on an app that declares data package(s) while
    still in ``owner`` data identity — every viewer would see the OWNER's
    own row-level slice, not their own (issue #2554).

    Shared by every mutation that can produce this state, not just the
    sharing endpoint itself: setting ``data_package_ids`` or flipping
    ``data_identity`` back to ``'owner'`` on an ALREADY broadly-shared app
    reaches the same state without ever calling the sharing endpoint, so
    each of those call sites re-checks this too (``app/api/data_apps.py``,
    ``src/data_apps/tables_service.py``) — a single point of truth for what
    "risky" means, so the three checks can't quietly drift apart.
    """
    return bool(group_ids) and bool(package_ids) and data_identity == "owner"


def group_has_data_package_grant(group_id: str, package_id: str) -> bool:
    """Whether ``group_id`` already holds a ``resource_grants`` row on
    ``package_id`` — i.e. whether that audience has ANY existing right to
    this data source at all, independent of the app's ``data_identity``.

    This is a narrower question than :func:`broad_share_risk`: that check is
    about whether sharing a data app broadly leaves a VIEWER seeing the
    OWNER's row-level slice by mistake (an ``owner``-identity concern).
    This one is about whether the RECIPIENT has any standing to reach the
    declared package's data at all — relevant regardless of identity, since
    an ``owner``-identity app still runs its queries against real package
    tables and a ``viewer``-identity app still needs the recipient's own
    grant to resolve any rows (issue #2554, phase 4).

    ``group_id`` may be a real ``user_groups.id`` or the
    ``src.grant_scopes.EVERYONE_TARGET_ID`` sentinel — both are valid
    audience ids returned by :func:`src.grant_scopes.group_ids_for_resource`,
    which this reuses so the two call sites (this one, and the data-app
    broad-share-on-deploy check in ``src/data_apps/tables_service.py``)
    can't drift on what "shared with" means.
    """
    from src.grant_scopes import group_ids_for_resource

    return group_id in group_ids_for_resource("data_package", package_id)


def missing_package_grants(package_ids: list[str], group_ids: list[str]) -> dict[str, list[str]]:
    """Which of ``group_ids`` lack a grant on which of ``package_ids``.

    Returns ``{package_id: [group_id, ...]}`` — only for packages missing at
    least one grant, empty when every group in ``group_ids`` already holds a
    grant on every package in ``package_ids`` (or there is nothing to check:
    no packages declared, or nobody being shared with).

    The single computation behind the "does the sharing audience already
    have a right to this data source at all" guard (issue #2554 phase 4) —
    independent of ``data_identity`` and of :func:`broad_share_risk`, and
    called from both ``app/api/sharing.py::_guard_data_app_broad_share`` and
    ``app/api/data_apps.py::patch_data_app`` so neither drifts on what
    "already granted" means.

    Performance: fetches the grant audience for each package ONCE
    (``group_ids_for_resource``, which otherwise re-scans every
    ``data_package`` grant) rather than once per ``(package_id, group_id)``
    pair — the O(packages) fetch is the same either way, this just avoids
    re-doing it O(packages * groups) times.
    """
    if not package_ids or not group_ids:
        return {}
    from src.grant_scopes import EVERYONE_TARGET_ID, group_ids_for_resource

    missing: dict[str, list[str]] = {}
    for package_id in package_ids:
        granted = group_ids_for_resource("data_package", package_id)
        # An Everyone-scoped grant is the sentinel, not every concrete group
        # id — it satisfies every requested audience, named group or not.
        if EVERYONE_TARGET_ID in granted:
            continue
        lacking = [g for g in group_ids if g not in granted]
        if lacking:
            missing[package_id] = lacking
    return missing


_RISK_SCAN_LIMIT = 100000


def _share_risk_kind(row: Mapping[str, Any]) -> str | None:
    from src.data_apps.identity import data_identity_of

    if row.get("state") == "linked_hidden":
        return None
    if row.get("repo_mode") == "linked":
        return "linked"
    return "hosted" if data_identity_of(row) == "owner" else None


def broad_share_risks_for_table(table_id: str) -> list[dict[str, Any]]:
    from src.grant_scopes import group_ids_for_resource
    from src.repositories import data_apps_repo, data_packages_repo

    apps = [
        (row, kind, declared)
        for row in data_apps_repo().list(include_drafts=False, limit=_RISK_SCAN_LIMIT)
        if (kind := _share_risk_kind(row)) and (declared := declared_package_ids_of(row))
    ]
    if not apps:
        return []
    packages = data_packages_repo()
    containing: dict[str, bool] = {}
    for _, _, declared in apps:
        for package_id in declared:
            if package_id not in containing:
                containing[package_id] = any(t.get("id") == table_id for t in packages.list_tables(package_id))
    risks: list[dict[str, Any]] = []
    for row, kind, declared in apps:
        affected = [p for p in declared if containing.get(p)]
        if not affected:
            continue
        group_ids = group_ids_for_resource("data_app", row["slug"])
        if broad_share_risk(affected, "owner", group_ids):
            risks.append({"slug": row["slug"], "kind": kind, "group_ids": group_ids, "package_ids": affected})
    return risks


def packages_with_row_policy(package_ids: list[str]) -> list[str]:
    if not package_ids:
        return []
    from src.repositories import data_packages_repo, table_registry_repo

    packages = data_packages_repo()
    registry = table_registry_repo()
    flagged: list[str] = []
    for package_id in package_ids:
        if package_id in flagged:
            continue
        for table in packages.list_tables(package_id):
            row = registry.get(table["id"]) or {}
            if (row.get("access_policy_sql") or "").strip():
                flagged.append(package_id)
                break
    return flagged


def row_policy_hint(rls_package_ids: list[str], linked: bool = False) -> str:
    if not rls_package_ids:
        return ""
    if linked:
        return (
            f" Access policies (row filters or column masks) apply to {', '.join(rls_package_ids)}. Agnes does "
            "not run this app, so what each viewer sees depends on the identity the app itself queries Agnes with."
        )
    return (
        f" Access policies (row filters or column masks) apply to {', '.join(rls_package_ids)}: in 'owner' "
        "identity each viewer sees the owner's filtered data instead of their own. Switch to "
        "data_identity='viewer' unless this app deliberately shows everyone the same view."
    )


def broad_share_confirmation_detail(
    package_ids: list[str], hint_lead: str, hint_tail: str, linked: bool = False
) -> dict[str, Any]:
    rls_package_ids = packages_with_row_policy(package_ids)
    return {
        "error": "broad_share_needs_confirmation",
        "rls_package_ids": rls_package_ids,
        "hint": hint_lead + row_policy_hint(rls_package_ids, linked) + hint_tail,
        "data_package_ids": package_ids,
    }


def declared_package_ids_of(row: Mapping[str, Any] | None) -> list[str]:
    """The list of ``data_packages.id`` values a data app declares it is
    built on — ``[]`` for an absent key (DuckDB backend, or a row dict built
    before the column existed), ``None``, or any non-list value. Any non-string
    item is dropped rather than raising — a reader should never fail on a
    ``data_apps`` row it merely wants to describe."""
    value = row.get("data_package_ids") if row else None
    if not isinstance(value, list):
        return []
    return [v for v in value if isinstance(v, str)]
