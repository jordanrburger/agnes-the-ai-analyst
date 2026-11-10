from __future__ import annotations

import json
from collections.abc import Iterable, Mapping

from app.auth.pat_resolver import _DATA_APP_ALLOWED_EXACT, _DATA_APP_ALLOWED_SUBTREES

READ_DATA_SCOPE = "read:data"
MINTABLE_SCOPES = frozenset({READ_DATA_SCOPE})

_READ_METHODS = frozenset({"GET", "HEAD"})
_QUERY_METHODS = _READ_METHODS | {"POST"}


def _on_read_surface(method: str, path: str) -> bool:
    if path in _DATA_APP_ALLOWED_EXACT:
        return method in _QUERY_METHODS
    in_subtree = any(path == p or path.startswith(p + "/") for p in _DATA_APP_ALLOWED_SUBTREES)
    return in_subtree and method in _READ_METHODS


def admits(scope_ids: Iterable[object], method: str, path: str) -> bool:
    return any(scope_id == READ_DATA_SCOPE and _on_read_surface(method, path) for scope_id in scope_ids)


class InvalidTokenScope(ValueError):
    def __init__(self, scope_id: object):
        self.scope_id = scope_id
        super().__init__(f"{scope_id!r} is not a token scope: use {READ_DATA_SCOPE}")


def scopes_of(token_row: Mapping[str, object]) -> list[str]:
    value = token_row.get("token_scopes")
    if isinstance(value, str):
        value = json.loads(value)
    return [str(scope_id) for scope_id in value] if isinstance(value, list) else []


def normalize_scopes(scope_ids: Iterable[object]) -> list[str]:
    folded: list[str] = []
    for scope_id in scope_ids:
        if scope_id not in MINTABLE_SCOPES:
            raise InvalidTokenScope(scope_id)
        if scope_id not in folded:
            folded.append(str(scope_id))
    return folded
