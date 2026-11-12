from __future__ import annotations

from collections.abc import Iterable
from typing import Any

DRAFTER_GROUP = "Semantic drafter"
DRAFTER_GROUP_DESCRIPTION = (
    "System: the semantic-drafter identity the semantic auto-draft sweep runs as. "
    "Its Data Packages are the tables the sweep may draft."
)
GRANT_SOURCE = "semantic_drafter_access"

NOT_IN_A_DATA_PACKAGE = "not_in_a_data_package"
PACKAGE_NOT_GRANTED = "package_not_granted"


def _smallest_package_by_table() -> dict[str, dict[str, Any]]:
    from src.repositories import data_packages_repo

    packages = data_packages_repo()
    members = packages.list_member_ids_bulk()
    chosen: dict[str, tuple[int, str]] = {}
    for package_id, table_ids in members.items():
        for table_id in table_ids:
            current = chosen.get(table_id)
            if current is None or (len(table_ids), package_id) < current:
                chosen[table_id] = (len(table_ids), package_id)
    names: dict[str, str] = {}
    result: dict[str, dict[str, Any]] = {}
    for table_id, (size, package_id) in chosen.items():
        if package_id not in names:
            row = packages.get(package_id) or {}
            names[package_id] = str(row.get("name") or package_id)
        result[table_id] = {"id": package_id, "name": names[package_id], "table_count": size}
    return result


def drafter_access(table_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    from app.auth.system_users import ensure_semantic_drafter_user
    from src.rbac import can_access_table

    drafter = ensure_semantic_drafter_user()
    unreadable = [table_id for table_id in table_ids if not can_access_table(drafter, table_id)]
    packages = _smallest_package_by_table() if unreadable else {}
    access: dict[str, dict[str, Any]] = {}
    for table_id in unreadable:
        package = packages.get(table_id)
        access[table_id] = {
            "reason": PACKAGE_NOT_GRANTED if package else NOT_IN_A_DATA_PACKAGE,
            "package": package,
        }
    return access


def unreadable_uncovered_tables() -> list[dict[str, Any]]:
    from src.semantic_autodraft import draftable
    from src.semantic_coverage import tables_without_semantic_coverage

    tables = draftable(tables_without_semantic_coverage())
    access = drafter_access(table["id"] for table in tables)
    return [
        {"table_id": table["id"], "name": table.get("name") or table["id"], **access[table["id"]]}
        for table in tables
        if table["id"] in access
    ]


def drafter_system_group_id() -> str | None:
    from src.repositories import user_groups_repo

    group = user_groups_repo().get_by_name(DRAFTER_GROUP)
    return str(group["id"]) if group and group.get("is_system") else None


class DrafterGroupNotExclusive(Exception):
    pass


def _drafter_group_id(drafter_id: str) -> str:
    from src.repositories import user_group_members_repo, user_groups_repo

    group = user_groups_repo().ensure_system_strict(DRAFTER_GROUP, DRAFTER_GROUP_DESCRIPTION)
    if group is None:
        raise DrafterGroupNotExclusive(f"A group named {DRAFTER_GROUP!r} already exists and is not a system group.")
    members = user_group_members_repo()
    others = [row for row in members.list_members_for_group(group["id"]) if row.get("id") != drafter_id]
    if others:
        raise DrafterGroupNotExclusive(
            f"The {DRAFTER_GROUP!r} group has members besides the semantic drafter; remove them first."
        )
    members.add_member(drafter_id, group["id"], source="system_seed", added_by="src.semantic_drafter_access")
    return str(group["id"])


def _ensure_required_grant(group_id: str, package_id: str, assigned_by: str | None) -> None:
    from app.resource_types import ResourceType
    from src.repositories import resource_grants_repo

    grants = resource_grants_repo()
    existing = [
        grant
        for grant in grants.list_all(resource_type=ResourceType.DATA_PACKAGE.value)
        if grant["group_id"] == group_id and grant["resource_id"] == package_id
    ]
    if not existing:
        grants.create(
            group_id,
            ResourceType.DATA_PACKAGE.value,
            package_id,
            assigned_by=assigned_by,
            requirement="required",
            source=GRANT_SOURCE,
        )
        return
    for grant in existing:
        if grant.get("requirement") != "required":
            grants.update_requirement(grant["id"], "required")


def grant_drafter_access(table_ids: Iterable[str], assigned_by: str | None) -> dict[str, Any]:
    from app.auth.system_users import ensure_semantic_drafter_user

    access = drafter_access(table_ids)
    grantable = {table_id: entry["package"] for table_id, entry in access.items() if entry["package"]}
    unfixable = sorted(table_id for table_id, entry in access.items() if not entry["package"])
    granted: dict[str, dict[str, Any]] = {}
    if grantable:
        group_id = _drafter_group_id(ensure_semantic_drafter_user()["id"])
        for table_id, package in sorted(grantable.items()):
            entry = granted.setdefault(
                package["id"], {"package_id": package["id"], "package_name": package["name"], "table_ids": []}
            )
            entry["table_ids"].append(table_id)
        for package_id in granted:
            _ensure_required_grant(group_id, package_id, assigned_by)
    return {"granted": list(granted.values()), "not_in_a_data_package": unfixable}
