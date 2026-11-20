"""Who may widen the audience of a Service app, and what they are told.

A Service app reads data with its service account's grants, so everyone who
opens it sees what the account may see. Only an admin binds an app to an
account, so only an admin widens who opens it, and only after confirming.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from src.data_apps.identity import service_account_of
from src.grant_scopes import EVERYONE_TARGET_ID

SHARE_ADMIN_ONLY = "service_app_share_admin_only"
SHARE_NEEDS_CONFIRMATION = "service_app_share_needs_confirmation"


def account_name(account_id: str) -> str:
    from src.repositories import users_repo

    account = users_repo().get_by_id(account_id) or {}
    return str(account.get("name") or account_id)


def newly_added_group_ids(requested: Iterable[str], current: Iterable[str]) -> list[str]:
    current_ids = set(current)
    if EVERYONE_TARGET_ID in current_ids:
        return []
    return [group_id for group_id in dict.fromkeys(requested) if group_id and group_id not in current_ids]


def admin_only_detail(row: Mapping[str, Any]) -> dict[str, Any]:
    account_id = str(service_account_of(row))
    name = account_name(account_id)
    return {
        "error": SHARE_ADMIN_ONLY,
        "service_account": {"id": account_id, "name": name},
        "message": (
            f"This app runs as the service account {name}, so everyone who opens it sees what {name} may see. "
            "Only an admin shares it with a group or with everyone."
        ),
    }


def _confirmation(account_id: str, group_ids: list[str], message: str, retry: str) -> dict[str, Any]:
    return {
        "error": SHARE_NEEDS_CONFIRMATION,
        "service_account": {"id": account_id, "name": account_name(account_id)},
        "group_ids": group_ids,
        "message": message,
        "hint": f"{message} {retry}",
    }


def share_confirmation_detail(row: Mapping[str, Any], group_ids: list[str]) -> dict[str, Any]:
    account_id = str(service_account_of(row))
    name = account_name(account_id)
    return _confirmation(
        account_id,
        group_ids,
        f"This app runs as the service account {name}: everyone in the groups you add will see what {name} "
        "may see, not only what they may see themselves.",
        "Resend with confirm_broad_share=true to share anyway.",
    )


def bind_confirmation_detail(account_id: str, group_ids: list[str]) -> dict[str, Any]:
    name = account_name(account_id)
    return _confirmation(
        account_id,
        group_ids,
        f"This app is already shared, so once it runs as the service account {name} everyone it is shared "
        f"with will see what {name} may see, not only what they may see themselves.",
        "Resend with confirm_broad_share=true to bind it anyway, or make the app private first.",
    )
