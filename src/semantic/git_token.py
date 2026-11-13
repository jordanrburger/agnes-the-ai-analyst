from __future__ import annotations

import threading

from src.repositories import system_secrets_repo

_PREFIX = "semantic_source/"
_WRITE_LOCKS: dict[str, threading.Lock] = {}
_GUARD = threading.Lock()


def secret_name(source_id: str) -> str:
    return f"{_PREFIX}{source_id}/git_token"


def vault_token_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("semantic_source_vault_token"))


def stored_token(source_id: str) -> str | None:
    if not source_id or not vault_token_enabled():
        return None
    return system_secrets_repo().get(secret_name(source_id)) or None


def stored_source_ids(source_ids: list[str]) -> set[str]:
    if not source_ids or not vault_token_enabled():
        return set()
    names = set(system_secrets_repo().list_names_with_prefix(_PREFIX))
    return {sid for sid in source_ids if secret_name(sid) in names}


def store_token(source_id: str, value: str) -> None:
    system_secrets_repo().upsert(secret_name(source_id), value)


def clear_token(source_id: str) -> None:
    system_secrets_repo().delete(secret_name(source_id))


def write_lock(source_id: str) -> threading.Lock:
    with _GUARD:
        lock = _WRITE_LOCKS.get(source_id)
        if lock is None:
            lock = _WRITE_LOCKS[source_id] = threading.Lock()
        return lock
