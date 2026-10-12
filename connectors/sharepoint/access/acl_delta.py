from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass

from connectors.sharepoint.access.ancestry import nearest_acl_root
from connectors.sharepoint.access.enumerate import EnumerationInvalid
from src.sharepoint_access.store_types import AclPageEffects, AclSetRead, FileMove, FolderParent


@dataclass(frozen=True)
class AclPagePlan:
    permission_reads: tuple[str, ...] = ()
    lost_roots: tuple[str, ...] = ()
    deleted_roots: tuple[str, ...] = ()
    folder_upserts: tuple[FolderParent, ...] = ()
    folder_deletes: tuple[str, ...] = ()
    moved_folders: tuple[str, ...] = ()
    new_folders: tuple[str, ...] = ()
    files: tuple[FolderParent, ...] = ()
    drive_root: str | None = None


@dataclass(frozen=True)
class PageState:
    roots: frozenset[str]
    folders: dict[str, str | None]
    removed_roots: tuple[str, ...]
    new_roots: frozenset[str]


def _parent_of(row: Mapping) -> str | None:
    parent = (row.get("parentReference") or {}).get("id")
    return parent if isinstance(parent, str) and parent else None


def plan_acl_page(
    rows: Iterable[Mapping], known_roots: Collection[str], folders: Mapping[str, str | None]
) -> AclPagePlan:
    reads: set[str] = set()
    lost: set[str] = set()
    deleted_roots: set[str] = set()
    upserts: dict[str, FolderParent] = {}
    deletes: set[str] = set()
    moved: set[str] = set()
    new: set[str] = set()
    files: dict[str, FolderParent] = {}
    drive_root: str | None = None
    for row in rows:
        item_id = row.get("id")
        if not item_id:
            continue
        if "deleted" in row:
            if item_id in known_roots:
                deleted_roots.add(item_id)
            if item_id in folders:
                deletes.add(item_id)
            continue
        is_root = "root" in row
        if is_root:
            if "shared" not in row:
                raise EnumerationInvalid("acl_cursor page lists the drive root without the shared facet")
            drive_root = item_id
        if "shared" in row:
            reads.add(item_id)
        elif item_id in known_roots and not is_root:
            lost.add(item_id)
        parent = None if is_root else _parent_of(row)
        if is_root or "folder" in row:
            if item_id not in folders:
                new.add(item_id)
                upserts[item_id] = FolderParent(item_id, parent)
            elif folders[item_id] != parent:
                moved.add(item_id)
                upserts[item_id] = FolderParent(item_id, parent)
        elif "file" in row:
            files[item_id] = FolderParent(item_id, parent)
    return AclPagePlan(
        permission_reads=tuple(sorted(reads)),
        lost_roots=tuple(sorted(lost - deleted_roots)),
        deleted_roots=tuple(sorted(deleted_roots)),
        folder_upserts=tuple(upserts[k] for k in sorted(upserts)),
        folder_deletes=tuple(sorted(deletes)),
        moved_folders=tuple(sorted(moved)),
        new_folders=tuple(sorted(new)),
        files=tuple(files[k] for k in sorted(files)),
        drive_root=drive_root,
    )


def page_state(
    plan: AclPagePlan, reads: Mapping[str, AclSetRead], known_roots: Collection[str], folders: Mapping[str, str | None]
) -> PageState:
    removed = set(plan.lost_roots) | set(plan.deleted_roots)
    for item_id in plan.permission_reads:
        if item_id not in reads and item_id in known_roots and item_id != plan.drive_root:
            removed.add(item_id)
    roots = (set(known_roots) - removed) | set(reads)
    after = dict(folders)
    for deleted in plan.folder_deletes:
        after.pop(deleted, None)
    for folder in plan.folder_upserts:
        after[folder.item_id] = folder.parent_item_id
    return PageState(
        roots=frozenset(roots),
        folders=after,
        removed_roots=tuple(sorted(removed)),
        new_roots=frozenset(set(reads) - set(known_roots)),
    )


def effects_from(
    plan: AclPagePlan,
    reads: Mapping[str, AclSetRead],
    state: PageState,
    file_roots: Mapping[str, str | None],
) -> AclPageEffects:
    sets = tuple(
        AclSetRead(
            read.root_item_id,
            nearest_acl_root(read.root_item_id, state.folders, state.roots, include_self=False),
            read.principals,
            read.exclusions,
            read.failed,
            read.error,
        )
        for _, read in sorted(reads.items())
    )
    rebinds = set(plan.moved_folders) | {i for i in state.new_roots if i in state.folders}
    return AclPageEffects(
        sets=sets,
        removed_roots=state.removed_roots,
        folder_upserts=plan.folder_upserts,
        folder_deletes=plan.folder_deletes,
        subtree_rebinds=tuple(sorted(rebinds - set(plan.folder_deletes))),
        file_moves=tuple(FileMove(f.item_id, f.parent_item_id, file_roots.get(f.item_id)) for f in plan.files),
    )
