from __future__ import annotations

import os
import string
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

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


MAX_EMAIL_LENGTH = 320
_UNIQUE_VIOLATION = "23505"
USERS_EMAIL_CONSTRAINT = "users_email_key"
_ASCII_FOLDER_CHARACTERS = frozenset(string.ascii_lowercase + string.digits + "._@-")


def valid_address(email: str) -> str:
    refusal = AccountChangeRefused("invalid_email", "the new address is not a valid email address", 422)
    if not isinstance(email, str) or any(character.isspace() or not character.isprintable() for character in email):
        raise refusal
    address = normalize_email(email)
    local, at, domain = address.partition("@")
    if (
        not at
        or not local
        or "@" in domain
        or "." not in domain
        or domain.startswith(".")
        or domain.endswith(".")
        or len(address) > MAX_EMAIL_LENGTH
    ):
        raise refusal
    return address


def _ascii_folder(folder: str) -> str:
    return "".join(character if character in _ASCII_FOLDER_CHARACTERS else "_" for character in folder)


def refuse_workdir_collision(conn: Connection, address: str, own_ids: tuple[str, ...]) -> None:
    from app.chat.workdir import _safe_email_dir

    folder = _safe_email_dir(address)
    rows = conn.execute(
        sa.text(
            "SELECT email FROM users WHERE id <> ALL(:ids) "
            "AND (regexp_replace(translate(email, :upper, :lower), '[^a-z0-9._@-]', '_', 'g') = :ascii_folder "
            "OR email ~ '[^!-~]')"
        ),
        {
            "ids": list(own_ids),
            "ascii_folder": _ascii_folder(folder),
            "upper": string.ascii_uppercase,
            "lower": string.ascii_lowercase,
        },
    ).all()
    if any(_safe_email_dir(normalize_email(row.email)) == folder for row in rows):
        raise AccountChangeRefused(
            "workdir_collision",
            "another account's address maps to the same chat workspace folder as the new address; "
            "moving it would displace that account's workspace",
        )


def raise_if_address_taken(error: IntegrityError) -> None:
    diag = getattr(error.orig, "diag", None)
    if (
        getattr(error.orig, "sqlstate", None) == _UNIQUE_VIOLATION
        and getattr(diag, "constraint_name", None) == USERS_EMAIL_CONSTRAINT
    ):
        raise AccountChangeRefused(
            "email_taken", "another account took this address at the same moment; nothing was changed"
        ) from None
