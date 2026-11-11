from __future__ import annotations

from fastapi import HTTPException, Query

from src.owned_groups import TERM

SYNC_MANAGED_SENTINELS: dict[str, tuple[str, str, str]] = {
    "system:google-sync": ("google_managed_readonly", "Google Workspace", "admin.google.com"),
    "system:sharepoint-acl-sync": ("sharepoint_managed_readonly", "SharePoint ACL sync", "the source system"),
    "system:microsoft-sync": (
        "microsoft_managed_readonly",
        "Microsoft Entra ID group sync",
        "the Entra admin center",
    ),
    "system:okta-sync": ("okta_managed_readonly", "Okta group sync", "the Okta admin console"),
}


def sync_managed_reason(group: dict) -> tuple[str, str, str] | None:
    created_by = group.get("created_by") or ""
    if created_by in SYNC_MANAGED_SENTINELS:
        return SYNC_MANAGED_SENTINELS[created_by]
    if group.get("is_system"):
        from app.auth.group_sources import google_config
        from src.db import SYSTEM_ADMIN_GROUP

        admin_email = google_config.active().admin_group
        if admin_email and group.get("name") == SYSTEM_ADMIN_GROUP:
            return SYNC_MANAGED_SENTINELS["system:google-sync"]
    return None


def is_google_managed(group: dict) -> bool:
    reason = sync_managed_reason(group)
    return reason is not None and reason[0] == "google_managed_readonly"


def confirm_owned_write(
    confirm_owned: bool = Query(
        False,
        description=f"Confirm a change to a {TERM} another account owns; without it such a change is refused.",
    ),
) -> bool:
    return confirm_owned


def guard_group_write(group: dict, actor: dict, confirmed: bool) -> None:
    reason = sync_managed_reason(group)
    if reason is not None:
        code, source_name, where = reason
        raise HTTPException(
            status_code=409,
            detail={
                "code": code,
                "message": (
                    f"This group is managed by {source_name} and is read-only here. Add or remove members via {where}."
                ),
            },
        )
    owner_id = group.get("owner_id")
    if owner_id and owner_id != actor.get("id") and not confirmed:
        from src.repositories import users_repo

        owner = users_repo().get_by_id(owner_id) or {}
        owner_name = owner.get("name") or owner.get("email") or owner_id
        raise HTTPException(
            status_code=409,
            detail={
                "code": "group_owned",
                "owner_id": owner_id,
                "message": (
                    f"{group.get('name')!r} is an {TERM} owned by {owner_name}; its owner's next run may undo "
                    "your change. Confirm to change it anyway."
                ),
            },
        )
