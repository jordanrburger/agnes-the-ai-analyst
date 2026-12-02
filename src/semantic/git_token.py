from __future__ import annotations

import threading

from src.repositories import system_secrets_repo

_PREFIX = "semantic_source/"
_WRITE_LOCKS = tuple(threading.Lock() for _ in range(64))


def secret_name(source_id: str) -> str:
    return f"{_PREFIX}{source_id}/git_token"


def stored_token(source_id: str) -> str | None:
    if not source_id:
        return None
    return system_secrets_repo().get(secret_name(source_id)) or None


def stored_source_ids(source_ids: list[str]) -> set[str]:
    if not source_ids:
        return set()
    names = set(system_secrets_repo().list_names_with_prefix(_PREFIX))
    return {sid for sid in source_ids if secret_name(sid) in names}


def store_token(source_id: str, value: str) -> None:
    system_secrets_repo().upsert(secret_name(source_id), value)


def clear_token(source_id: str) -> None:
    system_secrets_repo().delete(secret_name(source_id))


def write_lock(source_id: str) -> threading.Lock:
    return _WRITE_LOCKS[hash(source_id) % len(_WRITE_LOCKS)]
