from __future__ import annotations

from collections.abc import Iterable

from src.sharepoint_access.scope import ReadScope


def collection_scope(corpus_ids: Iterable[str] | None, *, sp_enforced: bool = False) -> ReadScope:
    scope = ReadScope(principal=None, reader=None, sp_enforced=sp_enforced, bypass=False)
    ids = None if corpus_ids is None else frozenset(corpus_ids)
    scope.__dict__["_unwidened_collection_ids"] = ids
    scope.__dict__["accessible_collection_ids"] = ids
    return scope
