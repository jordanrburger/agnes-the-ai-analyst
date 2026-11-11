from __future__ import annotations

import os
from typing import Any

from src.accounts.errors import AccountChangeRefused
from src.user_identity import normalize_email


def seed_admin_email() -> str:
    from app.auth.dependencies import get_local_dev_email, is_local_dev_mode

    return normalize_email(
        os.environ.get("SEED_ADMIN_EMAIL") or (get_local_dev_email() if is_local_dev_mode() else None) or ""
    )


def privileged_addresses() -> frozenset[str]:
    from app.auth.super_admin import listed_super_admin_emails

    seed = seed_admin_email()
    return listed_super_admin_emails() | ({seed} if seed else frozenset())


def require_person(user: dict[str, Any] | None) -> dict[str, Any]:
    from src.repositories import account_merges_repo
    from src.service_accounts import HUMAN_KIND

    if user is None:
        raise AccountChangeRefused("user_not_found", "no account has this id", 404)
    if (user.get("kind") or HUMAN_KIND) != HUMAN_KIND:
        raise AccountChangeRefused("not_a_person", "this account is a service or system account, not a person")
    if account_merges_repo().merged_into(user["id"]):
        raise AccountChangeRefused("account_merged", "this account was merged into another account")
    return user
