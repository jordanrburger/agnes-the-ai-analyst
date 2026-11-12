from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class GitPerson:
    user: dict[str, Any] | None
    status: int


def is_own_person(user: object, payload: dict | None) -> bool:
    from app.auth.dependencies import is_person_token_payload
    from app.auth.session_principal import PRINCIPAL_TYPES
    from src.service_accounts import is_person
    from src.source_access.principal import is_view_as

    if isinstance(user, PRINCIPAL_TYPES) or not isinstance(user, dict):
        return False
    return is_person(user) and is_person_token_payload(payload) and not is_view_as(user)


def resolve_git_person(token: str) -> GitPerson:
    from app.auth.dependencies import is_person_token_payload
    from app.auth.jwt import verify_token
    from app.auth.pat_resolver import resolve_token_to_user

    payload = verify_token(token)
    if not payload:
        return GitPerson(user=None, status=401)
    if not is_person_token_payload(payload):
        return GitPerson(user=None, status=404)
    user, _ = resolve_token_to_user(None, token)
    if not user:
        return GitPerson(user=None, status=401)
    if not is_own_person(user, payload):
        return GitPerson(user=None, status=404)
    return GitPerson(user=user, status=200)
