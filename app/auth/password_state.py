from __future__ import annotations

from app.auth.provider_registry import provider_allowed


def has_password(user_id: str) -> bool:
    from app.auth.providers.sso import sso_forced_for_email
    from src.repositories import users_repo

    row = users_repo().get_by_id(user_id) or {}
    return bool(row.get("password_hash")) and not sso_forced_for_email(str(row.get("email") or ""))


def can_change_password(user_id: str) -> bool:
    return has_password(user_id) and bool(provider_allowed("password"))
