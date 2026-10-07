from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from connectors.sharepoint.drive_paths import scope_kind, under_prefix

GRAPH_STABLE_ID_PREFIX = "graph:"
SCOPE_REL_ROOT_KEY = "rel_root"


@dataclass(frozen=True)
class FeedingScope:
    drive_id: str | None
    root_path: str | None


@dataclass(frozen=True)
class Ownership:
    root_path: str
    excluded_prefixes: tuple[str, ...]

    def owns(self, path: str) -> bool:
        if self.root_path and not under_prefix(path, (self.root_path,)):
            return False
        return not under_prefix(path, self.excluded_prefixes)


def feeding_scope(scope: Mapping[str, Any]) -> FeedingScope:
    source_scope_id = str(scope.get("source_scope_id") or "")
    kind = scope_kind(source_scope_id)
    if kind == "drive":
        return FeedingScope(drive_id=source_scope_id, root_path="")
    if kind == "folder" and scope.get("drive_id"):
        rel_root = scope.get(SCOPE_REL_ROOT_KEY)
        return FeedingScope(drive_id=str(scope["drive_id"]), root_path=rel_root if isinstance(rel_root, str) else None)
    return FeedingScope(drive_id=None, root_path=None)


def resolve_ownership(
    *,
    drive_id: str,
    root_path: str,
    is_folder_target: bool,
    own_excluded_prefixes: Iterable[str],
    other_feeds: Iterable[FeedingScope],
) -> Ownership | None:
    if is_folder_target and not root_path:
        return None
    excluded = list(own_excluded_prefixes)
    for feed in other_feeds:
        if feed.drive_id is None or feed.drive_id != drive_id:
            return None
        if not feed.root_path:
            return None
        excluded.append(feed.root_path)
    return Ownership(root_path=root_path, excluded_prefixes=tuple(excluded))


def still_fed(path: str, collection_roots: Iterable[str]) -> bool:
    return any(not root or under_prefix(path, (root,)) for root in collection_roots)


def stable_ids_to_remove(
    *,
    owned_documents: Iterable[tuple[str, str]],
    seen_item_ids: Collection[str],
    ownership: Ownership,
) -> list[str]:
    if not seen_item_ids:
        return []
    seen_stable_ids = {f"{GRAPH_STABLE_ID_PREFIX}{item_id}" for item_id in seen_item_ids}
    return [
        stable_id
        for stable_id, path in owned_documents
        if stable_id.startswith(GRAPH_STABLE_ID_PREFIX) and stable_id not in seen_stable_ids and ownership.owns(path)
    ]
