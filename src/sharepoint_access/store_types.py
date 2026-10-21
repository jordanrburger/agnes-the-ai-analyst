from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum


@dataclass(frozen=True, order=True)
class Principal:
    kind: str
    ref: str


@dataclass(frozen=True)
class Exclusion:
    permission_id: str
    entry_kind: str
    principal: str | None
    reason: str
    link_scope: str | None = None
    redeemer_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class AclSetRead:
    root_item_id: str
    parent_root_item_id: str | None
    principals: frozenset[Principal] = frozenset()
    exclusions: tuple[Exclusion, ...] = ()
    failed: bool = False
    error: str | None = None

    def content_hash(self) -> str:
        lines = [f"p|{p.kind}|{p.ref}" for p in sorted(self.principals)]
        lines += [
            f"x|{x.permission_id}|{x.reason}|{x.entry_kind}|{x.link_scope or ''}|{x.principal or ''}|"
            f"{','.join(sorted(x.redeemer_ids))}"
            for x in sorted(self.exclusions, key=lambda e: e.permission_id)
        ]
        return hashlib.sha256("\n".join(lines).encode()).hexdigest()


class Stream(StrEnum):
    ACL = "acl"
    CONTENT = "content"


@dataclass(frozen=True)
class FileBinding:
    corpus_file_id: str
    item_id: str
    root_item_id: str
    parent_item_id: str | None = None


@dataclass(frozen=True)
class FolderParent:
    item_id: str
    parent_item_id: str | None


@dataclass(frozen=True)
class FileMove:
    item_id: str
    parent_item_id: str | None
    root_item_id: str | None


@dataclass(frozen=True)
class UnverifiedBinding:
    corpus_file_id: str
    item_id: str
    parent_item_id: str | None = None


@dataclass(frozen=True)
class WalkResult:
    site_id: str
    sets: tuple[AclSetRead, ...]
    bindings: tuple[FileBinding, ...]
    content_cursor: str | None
    acl_cursor: str | None
    stats: dict = field(default_factory=dict)
    folders: tuple[FolderParent, ...] = ()
    reads_at: datetime | None = None
    reads_binding_version: int | None = None


@dataclass(frozen=True)
class AclPageEffects:
    sets: tuple[AclSetRead, ...] = ()
    removed_roots: tuple[str, ...] = ()
    folder_upserts: tuple[FolderParent, ...] = ()
    folder_deletes: tuple[str, ...] = ()
    subtree_rebinds: tuple[str, ...] = ()
    file_moves: tuple[FileMove, ...] = ()
    bindings_read_version: int | None = None


@dataclass(frozen=True)
class ChangedSet:
    acl_set_id: int
    root_item_id: str
    version: int
    exclusions: tuple[Exclusion, ...]


@dataclass(frozen=True)
class CommitReport:
    changed: tuple[ChangedSet, ...]
    sets_total: int
    bound: int
    unverified: int
    deleted_sets: int


class LeaseLost(RuntimeError):
    pass
