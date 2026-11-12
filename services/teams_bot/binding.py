from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta
from urllib.parse import quote

from src.repositories import teams_identities_repo
from src.repositories.teams_identities_pg import TeamsAccount, TeamsBindingThrottled

CODE_TTL = timedelta(minutes=10)
ISSUE_WINDOW = timedelta(minutes=10)
MAX_ISSUES_PER_WINDOW = 3
BIND_PATH = "/teams/bind"

__all__ = [
    "BIND_PATH",
    "CODE_TTL",
    "TeamsAccount",
    "TeamsBindingThrottled",
    "bind_link",
    "bind_prompt",
    "issue_code",
    "peek_code",
    "redeem_code",
    "user_id_for",
]


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def issue_code(account: TeamsAccount) -> str:
    if not (account.display_name or "").strip():
        raise ValueError("a Teams binding code needs the Teams account's display name")
    code = secrets.token_urlsafe(32)
    teams_identities_repo().issue_code(
        account,
        code_hash=_hash(code),
        ttl=CODE_TTL,
        window=ISSUE_WINDOW,
        max_per_window=MAX_ISSUES_PER_WINDOW,
    )
    return code


def peek_code(code: str) -> TeamsAccount | None:
    if not code:
        return None
    return teams_identities_repo().peek_code(_hash(code))


def redeem_code(code: str, user_id: str) -> TeamsAccount | None:
    if not code:
        return None
    return teams_identities_repo().redeem_code(_hash(code), user_id)


def user_id_for(tenant_id: str, aad_object_id: str) -> str | None:
    return teams_identities_repo().user_id_for(tenant_id, aad_object_id)


def bind_link(public_url: str, code: str) -> str:
    return f"{(public_url or '').rstrip('/')}{BIND_PATH}#code={quote(code, safe='')}"


def bind_prompt(public_url: str, code: str, brand: str = "Agnes") -> str:
    return (
        f"Welcome! To use {brand} here, link your Teams account to your {brand} account. "
        f"Open this link while signed in to {brand} and confirm: {bind_link(public_url, code)} "
        "(the link works once and expires in 10 minutes)."
    )
