from __future__ import annotations

from collections.abc import Collection, Mapping
from urllib.parse import quote

from connectors.sharepoint.access.http import AccessHttp
from connectors.sharepoint.graph_client import GRAPH_BASE, SharePointGraphError

MAX_DEPTH = 256


def nearest_acl_root(
    item_id: str, parents: Mapping[str, str | None], roots: Collection[str], *, include_self: bool = True
) -> str | None:
    current: str | None = item_id if include_self else parents.get(item_id)
    if not include_self and item_id not in parents:
        return None
    for _ in range(MAX_DEPTH):
        if current is None:
            return None
        if current in roots:
            return current
        if current not in parents:
            return None
        current = parents[current]
    return None


def in_scope(
    item_id: str,
    parents: Mapping[str, str | None],
    scope_folder_ids: Collection[str],
    drive_root_id: str | None,
) -> bool | None:
    current: str | None = item_id
    for _ in range(MAX_DEPTH):
        if current is None:
            return None
        if current in scope_folder_ids:
            return True
        if current == drive_root_id:
            return False
        if current not in parents:
            return None
        current = parents[current]
    return None


def left_the_scope(
    item_id: str,
    parents: Mapping[str, str | None],
    scope_folder_ids: Collection[str],
    drive_root_id: str | None,
) -> bool:
    return in_scope(item_id, parents, scope_folder_ids, drive_root_id) is False


class ParentSource:
    def __init__(
        self,
        http: AccessHttp,
        drive_id: str,
        folders: Mapping[str, str | None],
        *,
        max_lookups: int = 50,
        max_depth: int = 20,
    ) -> None:
        self._http = http
        self._drive_id = drive_id
        self._parents: dict[str, str | None] = dict(folders)
        self._roots: set[str] = set()
        self._gone: set[str] = set()
        self._lookups = 0
        self.lookup_errors = 0
        self._max_lookups = max_lookups
        self._max_depth = max_depth

    def learn(self, item_id: str, parent_id: str | None, *, is_root: bool = False) -> None:
        if is_root:
            self._roots.add(item_id)
        else:
            self._parents[item_id] = parent_id or None

    async def _look_up(self, item_id: str) -> None:
        self._lookups += 1
        url = f"{GRAPH_BASE}/drives/{quote(self._drive_id, safe='!')}/items/{quote(item_id, safe='!')}"
        try:
            body = await self._http.get_json(url, params={"$select": "id,parentReference,root"})
        except SharePointGraphError as exc:
            if exc.status_code == 404:
                self._gone.add(item_id)
            else:
                self.lookup_errors += 1
            self._parents[item_id] = None
            return
        reference = body.get("parentReference")
        reference = reference if isinstance(reference, dict) else {}
        other_drive = reference.get("driveId")
        if isinstance(other_drive, str) and other_drive != self._drive_id:
            self._gone.add(item_id)
            self._parents[item_id] = None
            return
        if body.get("root") is not None:
            self._roots.add(item_id)
            return
        parent_id = reference.get("id")
        self._parents[item_id] = parent_id if isinstance(parent_id, str) and parent_id else None

    async def _known(self, item_id: str) -> bool:
        if item_id in self._parents or item_id in self._roots:
            return True
        if self._lookups >= self._max_lookups:
            return False
        await self._look_up(item_id)
        return True

    async def _load_chain(self, item_id: str, stop_at: Collection[str]) -> None:
        current: str | None = item_id
        for _ in range(self._max_depth):
            if current is None or current in stop_at or current in self._roots or current in self._gone:
                return
            if not await self._known(current):
                return
            current = self._parents.get(current)

    def _drive_root(self) -> str | None:
        return next(iter(self._roots), None)

    async def nearest_acl_root(self, item_id: str, roots: Collection[str]) -> str | None:
        await self._load_chain(item_id, roots)
        return nearest_acl_root(item_id, self._parents, roots)

    async def in_scope(self, item_id: str, scope_folder_ids: Collection[str], *, whole_drive: bool) -> bool | None:
        if not await self._known(item_id):
            return None
        if item_id in self._gone:
            return False
        if whole_drive:
            return True
        await self._load_chain(item_id, scope_folder_ids)
        return in_scope(item_id, self._parents, scope_folder_ids, self._drive_root())

    async def left_the_scope(self, item_id: str, scope_folder_ids: Collection[str], *, whole_drive: bool) -> bool:
        return await self.in_scope(item_id, scope_folder_ids, whole_drive=whole_drive) is False

    async def ancestors(self, item_id: str) -> list[str]:
        await self._load_chain(item_id, ())
        return ancestor_folders(item_id, self._parents, self._roots)

    @property
    def lookups(self) -> int:
        return self._lookups

    @property
    def incomplete(self) -> bool:
        return self.lookup_errors > 0 or self._lookups >= self._max_lookups

    def folder_links(self, exclude: Collection[str]) -> dict[str, str | None]:
        return {item: parent for item, parent in self._parents.items() if item not in exclude}

    def drive_root(self) -> str | None:
        return self._drive_root()


def ancestor_folders(item_id: str, parents: Mapping[str, str | None], roots: Collection[str] = ()) -> list[str]:
    chain: list[str] = []
    current = parents.get(item_id)
    for _ in range(MAX_DEPTH):
        if current is None:
            return chain
        chain.append(current)
        if current in roots or current not in parents:
            return chain
        current = parents[current]
    return chain
