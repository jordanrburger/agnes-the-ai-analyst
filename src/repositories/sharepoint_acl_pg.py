from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any, cast

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection, Engine, RowMapping

from src.models.sharepoint_access import (
    SpAclEntryExclusion,
    SpAclSet,
    SpAclSetPrincipal,
    SpDrive,
    SpDriveFolder,
    SpFileBinding,
    SpSiteGroupSnapshot,
    SpSitePolicy,
    SpWalkItem,
    SpWalkRead,
)
from src.repositories.sharepoint_fence_pg import lock_fenced, write_stream_cursor
from src.sharepoint_access.store_types import (
    AclPageEffects,
    AclSetRead,
    ChangedSet,
    CommitReport,
    FileMove,
    FolderParent,
    LeaseLost,
    Stream,
    UnverifiedBinding,
    WalkResult,
)

_GRAPH_PREFIX = "graph:"
_MAX_TREE_DEPTH = 10000
_CHUNK = 5000

_NEAREST_ROOT_ABOVE = sa.text(
    "WITH RECURSIVE up(item_id, parent_item_id, depth) AS ("
    " SELECT item_id, parent_item_id, 0 FROM sp_drive_folders"
    "  WHERE connection_id = :cid AND drive_id = :did AND item_id = :start"
    " UNION ALL"
    " SELECT f.item_id, f.parent_item_id, up.depth + 1 FROM sp_drive_folders f"
    "  JOIN up ON f.item_id = up.parent_item_id AND f.connection_id = :cid AND f.drive_id = :did"
    "  WHERE up.depth < :max_depth"
    ") SELECT s.root_item_id FROM up JOIN sp_acl_sets s"
    " ON s.connection_id = :cid AND s.drive_id = :did AND s.root_item_id = up.item_id"
    " ORDER BY up.depth LIMIT 1"
)

_SUBTREE = (
    "WITH RECURSIVE tree(item_id, inherited_root, own_root, depth) AS ("
    " SELECT f.item_id, CAST(:inherited AS text),"
    "  COALESCE((SELECT r.root_item_id FROM sp_acl_sets r WHERE r.connection_id = :cid"
    "   AND r.drive_id = :did AND r.root_item_id = f.item_id), CAST(:inherited AS text)), 0"
    " FROM sp_drive_folders f WHERE f.connection_id = :cid AND f.drive_id = :did AND f.item_id = :folder"
    " UNION ALL"
    " SELECT f.item_id, t.own_root, COALESCE(r.root_item_id, t.own_root), t.depth + 1"
    " FROM sp_drive_folders f JOIN tree t ON f.parent_item_id = t.item_id"
    "  AND f.connection_id = :cid AND f.drive_id = :did"
    " LEFT JOIN sp_acl_sets r ON r.connection_id = f.connection_id AND r.drive_id = f.drive_id"
    "  AND r.root_item_id = f.item_id"
    " WHERE t.depth < :max_depth) "
)

_REPARENT_FOLDER_SETS = sa.text(
    _SUBTREE + "UPDATE sp_acl_sets s SET parent_acl_set_id = p.id FROM tree t"
    " LEFT JOIN sp_acl_sets p ON p.connection_id = :cid AND p.drive_id = :did AND p.root_item_id = t.inherited_root"
    " WHERE s.connection_id = :cid AND s.drive_id = :did AND s.root_item_id = t.item_id"
)

_REPARENT_FILE_SETS = sa.text(
    _SUBTREE + "UPDATE sp_acl_sets s SET parent_acl_set_id = p.id FROM sp_file_bindings b"
    " JOIN tree t ON t.item_id = b.parent_item_id"
    " LEFT JOIN sp_acl_sets p ON p.connection_id = :cid AND p.drive_id = :did AND p.root_item_id = t.own_root"
    " WHERE b.connection_id = :cid AND b.drive_id = :did"
    " AND s.connection_id = :cid AND s.drive_id = :did AND s.root_item_id = b.item_id"
)

_REBIND_FILES = sa.text(
    _SUBTREE + "UPDATE sp_file_bindings b SET acl_set_id = p.id,"
    " binding_state = CASE WHEN p.id IS NULL THEN 'unverified' ELSE 'verified' END,"
    " binding_version = :version FROM tree t"
    " LEFT JOIN sp_acl_sets p ON p.connection_id = :cid AND p.drive_id = :did AND p.root_item_id = t.own_root"
    " WHERE b.connection_id = :cid AND b.drive_id = :did AND b.parent_item_id = t.item_id"
    " AND (CAST(:read_version AS bigint) IS NULL OR b.binding_version <= :read_version)"
    " AND NOT EXISTS (SELECT 1 FROM sp_acl_sets r WHERE r.connection_id = :cid AND r.drive_id = :did"
    "  AND r.root_item_id = b.item_id)"
)

_VERIFY = sa.text(
    "UPDATE sp_file_bindings b SET acl_set_id = s.id, binding_state = 'verified', binding_version = :version"
    " FROM unnest(CAST(:items AS text[]), CAST(:roots AS text[])) AS m(item_id, root_item_id)"
    " JOIN sp_acl_sets s ON s.connection_id = :cid AND s.drive_id = :did AND s.root_item_id = m.root_item_id"
    " WHERE b.connection_id = :cid AND b.drive_id = :did AND b.item_id = m.item_id"
    " AND b.binding_state = 'unverified' AND b.binding_version <= :read_version"
)


def _newer(fetched_at: datetime | None, than: datetime) -> bool:
    return fetched_at is not None and fetched_at > than


def _older_binding(bindings: sa.Table, read_version: int | None) -> sa.ColumnElement[bool]:
    if read_version is None:
        return sa.true()
    return bindings.c.binding_version <= read_version


def _among(column: sa.ColumnElement[Any], values: Iterable[Any]) -> sa.ColumnElement[bool]:
    return column == sa.any_(sa.bindparam(None, list(values), type_=ARRAY(column.type)))


def _now() -> datetime:
    return datetime.now(UTC)


def _top_down(sets: Iterable[AclSetRead]) -> list[AclSetRead]:
    by_root = {s.root_item_id: s for s in sets}

    def depth(read: AclSetRead) -> int:
        hops, parent, seen = 0, read.parent_root_item_id, {read.root_item_id}
        while parent is not None and parent in by_root and parent not in seen:
            seen.add(parent)
            hops += 1
            parent = by_root[parent].parent_root_item_id
        return hops

    return sorted(by_root.values(), key=depth)


class SharePointAclPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._drives = cast(sa.Table, SpDrive.__table__)
        self._sets = cast(sa.Table, SpAclSet.__table__)
        self._principals = cast(sa.Table, SpAclSetPrincipal.__table__)
        self._exclusions = cast(sa.Table, SpAclEntryExclusion.__table__)
        self._bindings = cast(sa.Table, SpFileBinding.__table__)
        self._groups = cast(sa.Table, SpSiteGroupSnapshot.__table__)
        self._folders = cast(sa.Table, SpDriveFolder.__table__)
        self._walk_items = cast(sa.Table, SpWalkItem.__table__)
        self._walk_reads = cast(sa.Table, SpWalkRead.__table__)

    def ensure_drive(self, connection_id: str, drive_id: str, site_id: str, web_url: str) -> None:
        stmt = pg_insert(self._drives).values(
            connection_id=connection_id, drive_id=drive_id, site_id=site_id, web_url=web_url
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["connection_id", "drive_id"], set_={"site_id": site_id, "web_url": web_url}
        )
        with self._engine.begin() as conn:
            conn.execute(stmt)

    def acquire_walk_lease(self, connection_id: str, drive_id: str) -> int:
        d = self._drives
        stmt = (
            sa.update(d)
            .where(d.c.connection_id == connection_id, d.c.drive_id == drive_id)
            .values(walk_epoch=d.c.walk_epoch + 1, walk_started_at=_now(), walk_error=None, walk_checkpoint=sa.null())
            .returning(d.c.walk_epoch)
        )
        with self._engine.begin() as conn:
            epoch = conn.execute(stmt).scalar_one_or_none()
            if epoch is not None:
                self._clear_staging(conn, connection_id, drive_id)
        if epoch is None:
            raise LookupError(f"drive {drive_id} of connection {connection_id} is not registered")
        return int(epoch)

    def _clear_staging(self, conn: Connection, connection_id: str, drive_id: str) -> None:
        for table in (self._walk_items, self._walk_reads):
            conn.execute(sa.delete(table).where(table.c.connection_id == connection_id, table.c.drive_id == drive_id))

    def walk_checkpoint(self, connection_id: str, drive_id: str) -> tuple[int, dict[str, Any] | None] | None:
        d = self._drives
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.select(d.c.walk_epoch, d.c.walk_checkpoint).where(
                    d.c.connection_id == connection_id, d.c.drive_id == drive_id
                )
            ).one_or_none()
        if row is None:
            return None
        return int(row[0]), row[1]

    def _set_checkpoint(
        self, conn: Connection, connection_id: str, drive_id: str, checkpoint: dict[str, Any] | None
    ) -> None:
        d = self._drives
        conn.execute(
            sa.update(d)
            .where(d.c.connection_id == connection_id, d.c.drive_id == drive_id)
            .values(walk_checkpoint=sa.null() if checkpoint is None else checkpoint)
        )

    def save_walk_checkpoint(self, connection_id: str, drive_id: str, epoch: int, checkpoint: dict[str, Any]) -> None:
        with self._engine.begin() as conn:
            lock_fenced(conn, self._drives, connection_id, drive_id, epoch, "walk_epoch")
            self._set_checkpoint(conn, connection_id, drive_id, checkpoint)

    def stage_walk_items(
        self,
        connection_id: str,
        drive_id: str,
        epoch: int,
        items: Iterable[tuple[str, str | None, str, bool]],
        checkpoint: dict[str, Any],
    ) -> None:
        merged: dict[str, tuple[str | None, str, bool]] = {}
        for item_id, parent_id, kind, shared in items:
            previous = merged.get(item_id)
            merged[item_id] = (parent_id, kind, shared or bool(previous and previous[2]))
        w = self._walk_items
        with self._engine.begin() as conn:
            lock_fenced(conn, self._drives, connection_id, drive_id, epoch, "walk_epoch")
            if merged:
                stmt = pg_insert(w).values(
                    [
                        {
                            "connection_id": connection_id,
                            "drive_id": drive_id,
                            "epoch": epoch,
                            "item_id": item_id,
                            "parent_id": parent_id,
                            "kind": kind,
                            "shared": shared,
                        }
                        for item_id, (parent_id, kind, shared) in merged.items()
                    ]
                )
                stmt = stmt.on_conflict_do_update(
                    index_elements=["connection_id", "drive_id", "epoch", "item_id"],
                    set_={
                        "parent_id": stmt.excluded.parent_id,
                        "kind": stmt.excluded.kind,
                        "shared": sa.or_(w.c.shared, stmt.excluded.shared),
                    },
                )
                conn.execute(stmt)
            self._set_checkpoint(conn, connection_id, drive_id, checkpoint)

    def stage_walk_reads(
        self,
        connection_id: str,
        drive_id: str,
        epoch: int,
        reads: Iterable[dict[str, Any]],
        checkpoint: dict[str, Any],
    ) -> None:
        rows = [{"connection_id": connection_id, "drive_id": drive_id, "epoch": epoch, **r} for r in reads]
        r = self._walk_reads
        with self._engine.begin() as conn:
            lock_fenced(conn, self._drives, connection_id, drive_id, epoch, "walk_epoch")
            if rows:
                stmt = pg_insert(r).values(rows)
                stmt = stmt.on_conflict_do_update(
                    index_elements=["connection_id", "drive_id", "epoch", "item_id"],
                    set_={
                        c: stmt.excluded[c]
                        for c in ("status", "principals", "exclusions", "site_group_entries", "error")
                    },
                )
                conn.execute(stmt)
            self._set_checkpoint(conn, connection_id, drive_id, checkpoint)

    def reset_walk_items(self, connection_id: str, drive_id: str, epoch: int) -> None:
        w = self._walk_items
        with self._engine.begin() as conn:
            lock_fenced(conn, self._drives, connection_id, drive_id, epoch, "walk_epoch")
            conn.execute(
                sa.delete(w).where(w.c.connection_id == connection_id, w.c.drive_id == drive_id, w.c.epoch == epoch)
            )

    def unread_walk_candidates(self, connection_id: str, drive_id: str, epoch: int) -> list[str]:
        w, r = self._walk_items, self._walk_reads
        stmt = (
            sa.select(w.c.item_id)
            .where(w.c.connection_id == connection_id, w.c.drive_id == drive_id, w.c.epoch == epoch, w.c.shared)
            .where(
                ~sa.exists().where(
                    r.c.connection_id == w.c.connection_id,
                    r.c.drive_id == w.c.drive_id,
                    r.c.epoch == w.c.epoch,
                    r.c.item_id == w.c.item_id,
                )
            )
            .order_by(w.c.item_id)
        )
        with self._engine.connect() as conn:
            return [str(row[0]) for row in conn.execute(stmt)]

    def staged_walk_items(
        self, connection_id: str, drive_id: str, epoch: int
    ) -> list[tuple[str, str | None, str, bool]]:
        w = self._walk_items
        stmt = sa.select(w.c.item_id, w.c.parent_id, w.c.kind, w.c.shared).where(
            w.c.connection_id == connection_id, w.c.drive_id == drive_id, w.c.epoch == epoch
        )
        with self._engine.connect() as conn:
            return [(str(a), b, str(c), bool(d)) for a, b, c, d in conn.execute(stmt)]

    def staged_walk_reads(self, connection_id: str, drive_id: str, epoch: int) -> list[dict[str, Any]]:
        r = self._walk_reads
        stmt = (
            sa.select(r.c.item_id, r.c.status, r.c.principals, r.c.exclusions, r.c.site_group_entries, r.c.error)
            .where(r.c.connection_id == connection_id, r.c.drive_id == drive_id, r.c.epoch == epoch)
            .order_by(r.c.item_id)
        )
        with self._engine.connect() as conn:
            return [dict(row) for row in conn.execute(stmt).mappings()]

    def fail_walk(self, connection_id: str, drive_id: str, epoch: int, error: str) -> bool:
        d = self._drives
        with self._engine.begin() as conn:
            try:
                lock_fenced(conn, d, connection_id, drive_id, epoch, "walk_epoch")
            except LeaseLost:
                return False
            conn.execute(
                sa.update(d)
                .where(d.c.connection_id == connection_id, d.c.drive_id == drive_id)
                .values(walk_error=error[:2000], walk_finished_at=_now(), walk_checkpoint=sa.null())
            )
            self._clear_staging(conn, connection_id, drive_id)
        return True

    def commit_walk(self, connection_id: str, drive_id: str, epoch: int, result: WalkResult) -> CommitReport:
        now = _now()
        d = self._drives
        with self._engine.begin() as conn:
            drive = lock_fenced(conn, d, connection_id, drive_id, epoch, "walk_epoch")
            binding_version = int(drive["binding_version"]) + 1
            self._replace_folder_tree(conn, connection_id, drive_id, result.folders)
            ids, changed = self._apply_sets(
                conn, connection_id, drive_id, result.sets, now, keep_newer_than=result.reads_at
            )
            written = {read.root_item_id for read in result.sets}
            bound = self._write_bindings(conn, connection_id, drive_id, result, ids, binding_version, now)
            unverified = self._unverify_unseen(conn, connection_id, drive_id, result, binding_version)
            deleted = self._delete_gone_sets(conn, connection_id, drive_id, written, keep_newer_than=result.reads_at)
            conn.execute(
                sa.update(d)
                .where(d.c.connection_id == connection_id, d.c.drive_id == drive_id)
                .values(
                    site_id=result.site_id,
                    content_cursor=sa.func.coalesce(d.c.content_cursor, result.content_cursor),
                    acl_cursor=result.acl_cursor,
                    acl_gap_since=None,
                    delta_status="ok",
                    delta_synced_at=now,
                    walk_finished_at=now,
                    walk_error=None,
                    binding_version=binding_version,
                    lease_epoch=d.c.lease_epoch + 1,
                    requested_gen=d.c.requested_gen + 1,
                    walk_stats=result.stats,
                    walk_checkpoint=sa.null(),
                )
            )
            self._clear_staging(conn, connection_id, drive_id)
        return CommitReport(
            changed=tuple(changed),
            sets_total=len(written),
            bound=bound,
            unverified=unverified,
            deleted_sets=deleted,
        )

    def commit_acl_page(
        self, connection_id: str, drive_id: str, epoch: int, effects: AclPageEffects, cursor: str | None
    ) -> CommitReport:
        now = _now()
        d = self._drives
        with self._engine.begin() as conn:
            drive = lock_fenced(conn, d, connection_id, drive_id, epoch, "lease_epoch")
            binding_version = int(drive["binding_version"]) + 1
            self._apply_folder_tree(conn, connection_id, drive_id, effects.folder_upserts, effects.folder_deletes)
            _, changed = self._apply_sets(conn, connection_id, drive_id, effects.sets, now)
            deleted = self._apply_roots(conn, connection_id, drive_id, effects.removed_roots, binding_version)
            bound = self._apply_file_moves(
                conn, connection_id, drive_id, effects.file_moves, binding_version, effects.bindings_read_version
            )
            for folder_id in effects.subtree_rebinds:
                bound += self._apply_rebinds(
                    conn, connection_id, drive_id, folder_id, binding_version, effects.bindings_read_version
                )
            conn.execute(
                sa.update(d)
                .where(d.c.connection_id == connection_id, d.c.drive_id == drive_id)
                .values(binding_version=binding_version)
            )
            write_stream_cursor(conn, d, connection_id, drive_id, Stream.ACL, epoch, cursor)
        return CommitReport(
            changed=tuple(changed),
            sets_total=len(effects.sets),
            bound=bound,
            unverified=0,
            deleted_sets=deleted,
        )

    def verify_unverified(
        self,
        connection_id: str,
        drive_id: str,
        epoch: int,
        resolved: Mapping[str, str],
        *,
        read_version: int,
    ) -> int:
        if not resolved:
            return 0
        d = self._drives
        with self._engine.begin() as conn:
            drive = lock_fenced(conn, d, connection_id, drive_id, epoch, "lease_epoch")
            result = conn.execute(
                _VERIFY,
                {
                    "cid": connection_id,
                    "did": drive_id,
                    "version": int(drive["binding_version"]),
                    "read_version": read_version,
                    "items": list(resolved.keys()),
                    "roots": list(resolved.values()),
                },
            )
        return int(result.rowcount or 0)

    @staticmethod
    def _collections_of(conn: Connection, file_ids: Iterable[str]) -> dict[str, str]:
        rows = conn.execute(
            sa.text("SELECT id, corpus_id FROM corpus_files WHERE id = ANY(:ids) FOR KEY SHARE"),
            {"ids": sorted(set(file_ids))},
        )
        return {str(r[0]): str(r[1]) for r in rows}

    def upsert_unverified_bindings(self, connection_id: str, drive_id: str, rows: Iterable[UnverifiedBinding]) -> int:
        batch = list(rows)
        if not batch:
            return 0
        d = self._drives
        with self._engine.begin() as conn:
            drive = (
                conn.execute(
                    sa.select(d.c.site_id, d.c.binding_version).where(
                        d.c.connection_id == connection_id, d.c.drive_id == drive_id
                    )
                )
                .mappings()
                .one_or_none()
            )
            if drive is None:
                raise LookupError(f"drive {drive_id} of connection {connection_id} is not registered")
            return self._write_unverified(conn, connection_id, drive_id, drive, batch, reindexed=False)

    def _write_unverified(
        self,
        conn: Connection,
        connection_id: str,
        drive_id: str,
        drive: RowMapping,
        batch: list[UnverifiedBinding],
        *,
        reindexed: bool,
    ) -> int:
        corpus_of = self._collections_of(conn, [x.corpus_file_id for x in batch])
        if reindexed:
            batch = [x for x in batch if x.corpus_file_id in corpus_of]
            if not batch:
                return 0
        values = [
            {
                "corpus_file_id": x.corpus_file_id,
                "corpus_id": corpus_of.get(x.corpus_file_id),
                "connection_id": connection_id,
                "site_id": drive["site_id"],
                "drive_id": drive_id,
                "item_id": x.item_id,
                "parent_item_id": x.parent_item_id,
                "acl_set_id": None,
                "binding_state": "unverified",
                "binding_version": drive["binding_version"],
            }
            for x in batch
        ]
        columns: tuple[str, ...] = ("corpus_id", "connection_id", "site_id", "drive_id", "item_id", "parent_item_id")
        if reindexed:
            columns = (*columns, "acl_set_id", "binding_state", "binding_version")
        b = self._bindings
        stmt = pg_insert(b)
        keeps_set_owner = None
        if not reindexed:
            keeps_set_owner = sa.or_(
                b.c.connection_id == stmt.excluded.connection_id,
                b.c.acl_set_id.is_(None),
                b.c.binding_state == "unverified",
            )
        stmt = stmt.on_conflict_do_update(
            index_elements=["corpus_file_id"],
            set_={col: stmt.excluded[col] for col in columns},
            where=keeps_set_owner,
        )
        return len(conn.execute(stmt.returning(b.c.corpus_file_id), values).all())

    def drop_binding(self, corpus_file_id: str) -> None:
        b = self._bindings
        with self._engine.begin() as conn:
            conn.execute(sa.delete(b).where(b.c.corpus_file_id == corpus_file_id))

    def insert_reindexed_bindings(self, connection_id: str, drive_id: str, rows: Iterable[UnverifiedBinding]) -> int:
        batch = list(rows)
        if not batch:
            return 0
        d = self._drives
        with self._engine.begin() as conn:
            drive = (
                conn.execute(
                    sa.update(d)
                    .where(d.c.connection_id == connection_id, d.c.drive_id == drive_id)
                    .values(binding_version=d.c.binding_version + 1, requested_gen=d.c.requested_gen + 1)
                    .returning(d.c.site_id, d.c.binding_version)
                )
                .mappings()
                .one_or_none()
            )
            if drive is None:
                return 0
            return self._write_unverified(conn, connection_id, drive_id, drive, batch, reindexed=True)

    def sets_due_refresh(self, connection_id: str, drive_id: str, older_than: datetime | None) -> list[dict[str, Any]]:
        s = self._sets
        stmt = sa.select(s.c.id, s.c.root_item_id, s.c.version, s.c.fetched_at, s.c.parent_acl_set_id).where(
            s.c.connection_id == connection_id, s.c.drive_id == drive_id
        )
        if older_than is not None:
            stmt = stmt.where(sa.or_(s.c.fetched_at.is_(None), s.c.fetched_at < older_than))
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt.order_by(s.c.id)).mappings()]

    def record_failed_attempts(self, set_ids: Iterable[int], error: str) -> int:
        ids = sorted(set(set_ids))
        if not ids:
            return 0
        s = self._sets
        stmt = (
            sa.update(s)
            .where(_among(s.c.id, ids))
            .values(last_attempt_at=_now(), last_attempt_status="failed", error_detail=error[:2000])
        )
        with self._engine.begin() as conn:
            return int(conn.execute(stmt).rowcount or 0)

    def refresh_set(self, set_id: int, expected_version: int, read: AclSetRead) -> tuple[bool, ChangedSet | None]:
        s = self._sets
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.select(
                        s.c.id,
                        s.c.connection_id,
                        s.c.drive_id,
                        s.c.root_item_id,
                        s.c.version,
                        s.c.principals_hash,
                        s.c.status,
                        s.c.parent_acl_set_id,
                    )
                    .where(s.c.id == set_id)
                    .with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if row is None or int(row["version"]) != expected_version:
                return False, None
            _, change = self._write_set(
                conn,
                row["connection_id"],
                row["drive_id"],
                read,
                row["parent_acl_set_id"],
                {read.root_item_id: dict(row)},
                _now(),
            )
        return True, change

    def orphan_files(self, collection_ids: Iterable[str]) -> list[tuple[str, str]]:
        wanted = sorted(set(collection_ids))
        if not wanted:
            return []
        sql = sa.text(
            "SELECT f.id, s.source_stable_id FROM corpus_files f "
            "JOIN corpus_file_sources s ON s.corpus_file_id = f.id "
            "LEFT JOIN sp_file_bindings b ON b.corpus_file_id = f.id "
            "WHERE f.corpus_id = ANY(:collections) AND f.sp_origin = 'sharepoint' AND b.corpus_file_id IS NULL "
            "AND s.source_stable_id LIKE :prefix ORDER BY f.id"
        )
        with self._engine.connect() as conn:
            return [
                (str(file_id), str(stable_id).removeprefix(_GRAPH_PREFIX))
                for file_id, stable_id in conn.execute(sql, {"collections": wanted, "prefix": f"{_GRAPH_PREFIX}%"})
            ]

    def unverified_items(self, connection_id: str, drive_id: str) -> list[tuple[str, str | None]]:
        b = self._bindings
        stmt = (
            sa.select(b.c.item_id, b.c.parent_item_id)
            .where(b.c.connection_id == connection_id, b.c.drive_id == drive_id, b.c.binding_state == "unverified")
            .distinct()
            .order_by(b.c.item_id)
        )
        with self._engine.connect() as conn:
            return [(str(i), p) for i, p in conn.execute(stmt)]

    def bound_items(self, connection_id: str, drive_id: str) -> dict[str, list[str]]:
        b = self._bindings
        stmt = sa.select(b.c.item_id, b.c.corpus_file_id).where(
            b.c.connection_id == connection_id, b.c.drive_id == drive_id
        )
        items: dict[str, list[str]] = {}
        with self._engine.connect() as conn:
            for item_id, file_id in conn.execute(stmt):
                items.setdefault(str(item_id), []).append(str(file_id))
        return items

    def binding_owner(self, corpus_file_id: str) -> str | None:
        b = self._bindings
        stmt = sa.select(b.c.connection_id).where(b.c.corpus_file_id == corpus_file_id)
        with self._engine.connect() as conn:
            value = conn.execute(stmt).scalar_one_or_none()
        return str(value) if value is not None else None

    def binding_version(self, connection_id: str, drive_id: str) -> int | None:
        d = self._drives
        stmt = sa.select(d.c.binding_version).where(d.c.connection_id == connection_id, d.c.drive_id == drive_id)
        with self._engine.connect() as conn:
            value = conn.execute(stmt).scalar_one_or_none()
        return int(value) if value is not None else None

    def bound_item_parents(self, connection_id: str, drive_id: str) -> dict[str, str | None]:
        b = self._bindings
        stmt = sa.select(b.c.item_id, b.c.parent_item_id).where(
            b.c.connection_id == connection_id, b.c.drive_id == drive_id
        )
        with self._engine.connect() as conn:
            return {str(i): p for i, p in conn.execute(stmt)}

    def folder_parents(self, connection_id: str, drive_id: str) -> dict[str, str | None]:
        f = self._folders
        stmt = sa.select(f.c.item_id, f.c.parent_item_id).where(
            f.c.connection_id == connection_id, f.c.drive_id == drive_id
        )
        with self._engine.connect() as conn:
            return {str(i): p for i, p in conn.execute(stmt)}

    def acl_roots(self, connection_id: str, drive_id: str) -> dict[str, int]:
        s = self._sets
        stmt = sa.select(s.c.root_item_id, s.c.id).where(s.c.connection_id == connection_id, s.c.drive_id == drive_id)
        with self._engine.connect() as conn:
            return {str(r): int(i) for r, i in conn.execute(stmt)}

    def _apply_sets(
        self,
        conn: Connection,
        connection_id: str,
        drive_id: str,
        reads: Iterable[AclSetRead],
        now: datetime,
        *,
        keep_newer_than: datetime | None = None,
    ) -> tuple[dict[str, int], list[ChangedSet]]:
        reads = list(reads)
        if not reads:
            return {}, []
        wanted = {r.root_item_id for r in reads} | {r.parent_root_item_id for r in reads if r.parent_root_item_id}
        existing = {
            row["root_item_id"]: dict(row)
            for row in conn.execute(
                sa.select(
                    self._sets.c.id,
                    self._sets.c.root_item_id,
                    self._sets.c.version,
                    self._sets.c.principals_hash,
                    self._sets.c.status,
                    self._sets.c.fetched_at,
                ).where(
                    self._sets.c.connection_id == connection_id,
                    self._sets.c.drive_id == drive_id,
                    _among(self._sets.c.root_item_id, sorted(wanted)),
                )
            ).mappings()
        }
        ids: dict[str, int] = {root: int(row["id"]) for root, row in existing.items()}
        changed: list[ChangedSet] = []
        for read in _top_down(reads):
            prior = existing.get(read.root_item_id)
            if keep_newer_than is not None and prior is not None and _newer(prior["fetched_at"], keep_newer_than):
                continue
            parent_id = ids.get(read.parent_root_item_id) if read.parent_root_item_id else None
            set_id, change = self._write_set(conn, connection_id, drive_id, read, parent_id, existing, now)
            ids[read.root_item_id] = set_id
            if change is not None:
                changed.append(change)
        return ids, changed

    def _apply_roots(
        self, conn: Connection, connection_id: str, drive_id: str, roots: Iterable[str], binding_version: int
    ) -> int:
        s, b = self._sets, self._bindings
        removed = 0
        for root in roots:
            row = conn.execute(
                sa.select(s.c.id, s.c.parent_acl_set_id).where(
                    s.c.connection_id == connection_id, s.c.drive_id == drive_id, s.c.root_item_id == root
                )
            ).one_or_none()
            if row is None:
                continue
            set_id, parent_id = int(row[0]), row[1]
            conn.execute(
                sa.update(b)
                .where(b.c.acl_set_id == set_id)
                .values(
                    acl_set_id=parent_id,
                    binding_state="verified" if parent_id is not None else "unverified",
                    binding_version=binding_version,
                )
            )
            conn.execute(sa.update(s).where(s.c.parent_acl_set_id == set_id).values(parent_acl_set_id=parent_id))
            conn.execute(sa.delete(s).where(s.c.id == set_id))
            removed += 1
        return removed

    def _apply_file_moves(
        self,
        conn: Connection,
        connection_id: str,
        drive_id: str,
        moves: Iterable[FileMove],
        binding_version: int,
        read_version: int | None = None,
    ) -> int:
        moves = list(moves)
        if not moves:
            return 0
        s, b = self._sets, self._bindings
        roots = {m.root_item_id for m in moves if m.root_item_id}
        set_ids = {
            str(r): int(i)
            for r, i in conn.execute(
                sa.select(s.c.root_item_id, s.c.id).where(
                    s.c.connection_id == connection_id, s.c.drive_id == drive_id, s.c.root_item_id.in_(sorted(roots))
                )
            )
        }
        touched = 0
        for move in moves:
            set_id = set_ids.get(move.root_item_id) if move.root_item_id else None
            result = conn.execute(
                sa.update(b)
                .where(
                    b.c.connection_id == connection_id,
                    b.c.drive_id == drive_id,
                    b.c.item_id == move.item_id,
                    _older_binding(b, read_version),
                )
                .values(
                    parent_item_id=move.parent_item_id,
                    acl_set_id=set_id,
                    binding_state="verified" if set_id is not None else "unverified",
                    binding_version=binding_version,
                )
            )
            touched += int(result.rowcount or 0)
        return touched

    def _apply_rebinds(
        self,
        conn: Connection,
        connection_id: str,
        drive_id: str,
        folder_id: str,
        binding_version: int,
        read_version: int | None = None,
    ) -> int:
        folder = conn.execute(
            sa.select(self._folders.c.parent_item_id).where(
                self._folders.c.connection_id == connection_id,
                self._folders.c.drive_id == drive_id,
                self._folders.c.item_id == folder_id,
            )
        ).one_or_none()
        if folder is None:
            return 0
        inherited = None
        if folder[0] is not None:
            inherited = conn.execute(
                _NEAREST_ROOT_ABOVE,
                {"cid": connection_id, "did": drive_id, "start": folder[0], "max_depth": _MAX_TREE_DEPTH},
            ).scalar_one_or_none()
        params = {
            "cid": connection_id,
            "did": drive_id,
            "folder": folder_id,
            "inherited": inherited,
            "max_depth": _MAX_TREE_DEPTH,
            "version": binding_version,
            "read_version": read_version,
        }
        conn.execute(_REPARENT_FOLDER_SETS, params)
        conn.execute(_REPARENT_FILE_SETS, params)
        return int(conn.execute(_REBIND_FILES, params).rowcount or 0)

    def _apply_folder_tree(
        self,
        conn: Connection,
        connection_id: str,
        drive_id: str,
        upserts: Iterable[FolderParent],
        deletes: Iterable[str],
    ) -> None:
        f = self._folders
        rows = [
            {
                "connection_id": connection_id,
                "drive_id": drive_id,
                "item_id": x.item_id,
                "parent_item_id": x.parent_item_id,
            }
            for x in upserts
        ]
        for start in range(0, len(rows), _CHUNK):
            stmt = pg_insert(f)
            conn.execute(
                stmt.on_conflict_do_update(
                    index_elements=["connection_id", "drive_id", "item_id"],
                    set_={"parent_item_id": stmt.excluded.parent_item_id},
                ),
                rows[start : start + _CHUNK],
            )
        gone = sorted(set(deletes))
        if gone:
            conn.execute(
                sa.delete(f).where(
                    f.c.connection_id == connection_id, f.c.drive_id == drive_id, _among(f.c.item_id, gone)
                )
            )

    def _replace_folder_tree(
        self, conn: Connection, connection_id: str, drive_id: str, folders: tuple[FolderParent, ...]
    ) -> None:
        f = self._folders
        known = {
            str(i)
            for (i,) in conn.execute(
                sa.select(f.c.item_id).where(f.c.connection_id == connection_id, f.c.drive_id == drive_id)
            )
        }
        keep = {x.item_id for x in folders}
        self._apply_folder_tree(conn, connection_id, drive_id, folders, known - keep)

    def _write_set(
        self,
        conn: Connection,
        connection_id: str,
        drive_id: str,
        read: AclSetRead,
        parent_id: int | None,
        existing: dict[str, dict[str, Any]],
        now: datetime,
    ) -> tuple[int, ChangedSet | None]:
        s = self._sets
        prior = existing.get(read.root_item_id)
        if read.failed:
            if prior is not None:
                conn.execute(
                    sa.update(s)
                    .where(s.c.id == prior["id"])
                    .values(
                        parent_acl_set_id=parent_id,
                        last_attempt_at=now,
                        last_attempt_status="failed",
                        error_detail=read.error,
                    )
                )
                return int(prior["id"]), None
            set_id = conn.execute(
                sa.insert(s)
                .values(
                    connection_id=connection_id,
                    drive_id=drive_id,
                    root_item_id=read.root_item_id,
                    parent_acl_set_id=parent_id,
                    version=0,
                    status="partial",
                    last_attempt_at=now,
                    last_attempt_status="failed",
                    error_detail=read.error,
                )
                .returning(s.c.id)
            ).scalar_one()
            return int(set_id), None
        digest = read.content_hash()
        if prior is not None and prior["status"] == "ok" and prior["principals_hash"] == digest:
            conn.execute(
                sa.update(s)
                .where(s.c.id == prior["id"])
                .values(
                    parent_acl_set_id=parent_id,
                    fetched_at=now,
                    last_attempt_at=now,
                    last_attempt_status="ok",
                    error_detail=None,
                )
            )
            return int(prior["id"]), None
        values = {
            "parent_acl_set_id": parent_id,
            "principals_hash": digest,
            "status": "ok",
            "fetched_at": now,
            "last_attempt_at": now,
            "last_attempt_status": "ok",
            "error_detail": None,
        }
        if prior is None:
            version = 1
            set_id = conn.execute(
                sa.insert(s)
                .values(
                    connection_id=connection_id,
                    drive_id=drive_id,
                    root_item_id=read.root_item_id,
                    version=version,
                    **values,
                )
                .returning(s.c.id)
            ).scalar_one()
        else:
            set_id = prior["id"]
            version = int(prior["version"]) + 1
            conn.execute(sa.update(s).where(s.c.id == set_id).values(version=version, **values))
        self._replace_entries(conn, int(set_id), version, read)
        return int(set_id), ChangedSet(
            acl_set_id=int(set_id), root_item_id=read.root_item_id, version=version, exclusions=read.exclusions
        )

    def _replace_entries(self, conn: Connection, set_id: int, version: int, read: AclSetRead) -> None:
        p, x = self._principals, self._exclusions
        if read.principals:
            conn.execute(
                sa.insert(p),
                [
                    {"acl_set_id": set_id, "version": version, "principal_kind": pr.kind, "principal_ref": pr.ref}
                    for pr in sorted(read.principals)
                ],
            )
        if read.exclusions:
            conn.execute(
                sa.insert(x),
                [
                    {
                        "acl_set_id": set_id,
                        "version": version,
                        "permission_id": ex.permission_id,
                        "entry_kind": ex.entry_kind,
                        "principal": ex.principal,
                        "reason": ex.reason,
                        "redeemer_ids": list(ex.redeemer_ids) or None,
                    }
                    for ex in {e.permission_id: e for e in read.exclusions}.values()
                ],
            )
        conn.execute(sa.delete(p).where(p.c.acl_set_id == set_id, p.c.version < version))
        conn.execute(sa.delete(x).where(x.c.acl_set_id == set_id, x.c.version < version))

    def _write_bindings(
        self,
        conn: Connection,
        connection_id: str,
        drive_id: str,
        result: WalkResult,
        ids: dict[str, int],
        binding_version: int,
        now: datetime,
    ) -> int:
        bound = [b for b in result.bindings if b.root_item_id in ids]
        corpus_of = self._collections_of(conn, [b.corpus_file_id for b in bound])
        rows = [
            {
                "corpus_file_id": b.corpus_file_id,
                "corpus_id": corpus_of.get(b.corpus_file_id),
                "connection_id": connection_id,
                "site_id": result.site_id,
                "drive_id": drive_id,
                "item_id": b.item_id,
                "acl_set_id": ids[b.root_item_id],
                "binding_state": "verified",
                "binding_version": binding_version,
                "parent_item_id": b.parent_item_id,
                "bound_at": now,
            }
            for b in bound
        ]
        if not rows:
            return 0
        stmt = pg_insert(self._bindings)
        stmt = stmt.on_conflict_do_update(
            index_elements=["corpus_file_id"],
            set_={
                col: stmt.excluded[col]
                for col in (
                    "corpus_id",
                    "connection_id",
                    "site_id",
                    "drive_id",
                    "item_id",
                    "acl_set_id",
                    "binding_state",
                    "binding_version",
                    "parent_item_id",
                    "bound_at",
                )
            },
            where=_older_binding(self._bindings, result.reads_binding_version),
        )
        conn.execute(stmt, rows)
        return len(rows)

    def _unverify_unseen(
        self, conn: Connection, connection_id: str, drive_id: str, result: WalkResult, binding_version: int
    ) -> int:
        b = self._bindings
        stmt = sa.update(b).where(
            b.c.connection_id == connection_id,
            b.c.drive_id == drive_id,
            b.c.binding_state == "verified",
            b.c.binding_version < binding_version,
            _older_binding(b, result.reads_binding_version),
        )
        return int(conn.execute(stmt.values(binding_state="unverified")).rowcount or 0)

    def _delete_gone_sets(
        self,
        conn: Connection,
        connection_id: str,
        drive_id: str,
        keep_ids: set[str],
        *,
        keep_newer_than: datetime | None = None,
    ) -> int:
        s = self._sets
        stmt = sa.delete(s).where(s.c.connection_id == connection_id, s.c.drive_id == drive_id)
        if keep_newer_than is not None:
            stmt = stmt.where(sa.or_(s.c.fetched_at.is_(None), s.c.fetched_at <= keep_newer_than))
        if keep_ids:
            stmt = stmt.where(sa.not_(_among(s.c.root_item_id, sorted(keep_ids))))
        return int(conn.execute(stmt).rowcount or 0)

    def ingested_items(self, collection_ids: Iterable[str]) -> dict[str, list[str]]:
        wanted = sorted(set(collection_ids))
        if not wanted:
            return {}
        sql = sa.text(
            "SELECT s.source_stable_id, s.corpus_file_id FROM corpus_file_sources s "
            "JOIN corpus_files f ON f.id = s.corpus_file_id "
            "WHERE s.corpus_id = ANY(:collections) AND s.source_stable_id LIKE :prefix"
        )
        items: dict[str, list[str]] = {}
        with self._engine.connect() as conn:
            for stable_id, file_id in conn.execute(sql, {"collections": wanted, "prefix": f"{_GRAPH_PREFIX}%"}):
                items.setdefault(stable_id.removeprefix(_GRAPH_PREFIX), []).append(file_id)
        return items

    def unbound_sharepoint_files(self, collection_ids: Iterable[str]) -> dict[str, int]:
        wanted = sorted(set(collection_ids))
        if not wanted:
            return {"unbound": 0, "unanchored": 0}
        sql = sa.text(
            "SELECT count(*) FILTER (WHERE b.corpus_file_id IS NULL) AS unbound, "
            "count(*) FILTER (WHERE b.corpus_file_id IS NULL AND s.corpus_file_id IS NULL) AS unanchored "
            "FROM corpus_files f "
            "LEFT JOIN sp_file_bindings b ON b.corpus_file_id = f.id "
            "LEFT JOIN corpus_file_sources s ON s.corpus_file_id = f.id "
            "WHERE (f.corpus_id = ANY(:collections) OR s.corpus_id = ANY(:collections)) AND f.sp_origin = 'sharepoint'"
        )
        with self._engine.connect() as conn:
            row = conn.execute(sql, {"collections": wanted}).mappings().one()
        return {"unbound": int(row["unbound"] or 0), "unanchored": int(row["unanchored"] or 0)}

    def files_not_ready(self, collection_ids: Iterable[str], fresh_after: datetime) -> int:
        wanted = sorted(set(collection_ids))
        if not wanted:
            return 0
        sql = sa.text(
            "SELECT count(*) FROM corpus_files f "
            "WHERE f.corpus_id = ANY(:collections) AND f.sp_origin = 'sharepoint' AND NOT EXISTS ("
            "SELECT 1 FROM sp_file_bindings b "
            "JOIN sp_acl_sets s ON s.id = b.acl_set_id "
            "JOIN sp_drives d ON (d.connection_id, d.drive_id) = (s.connection_id, s.drive_id) "
            "WHERE b.corpus_file_id = f.id AND b.binding_state = 'verified' AND s.status = 'ok' "
            "AND s.fetched_at >= :fresh_after AND d.delta_synced_at >= :fresh_after)"
        )
        with self._engine.connect() as conn:
            return int(conn.execute(sql, {"collections": wanted, "fresh_after": fresh_after}).scalar_one() or 0)

    def purge_connection(self, connection_id: str) -> int:
        roots = (self._drives, self._groups, cast(sa.Table, SpSitePolicy.__table__))
        with self._engine.begin() as conn:
            return sum(
                conn.execute(sa.delete(t).where(t.c.connection_id == connection_id)).rowcount or 0 for t in roots
            )

    def connection_ids(self) -> set[str]:
        roots = (self._drives, self._groups, cast(sa.Table, SpSitePolicy.__table__))
        stmt = sa.union(*(sa.select(t.c.connection_id) for t in roots))
        with self._engine.connect() as conn:
            return {str(r[0]) for r in conn.execute(stmt)}

    def connections_with_walk(self, connection_ids: Iterable[str]) -> set[str]:
        wanted = sorted(set(connection_ids))
        if not wanted:
            return set()
        d = self._drives
        stmt = (
            sa.select(d.c.connection_id)
            .where(d.c.connection_id.in_(wanted), d.c.walk_started_at.is_not(None))
            .distinct()
        )
        with self._engine.connect() as conn:
            return {str(r[0]) for r in conn.execute(stmt)}

    def drive_status(self, connection_id: str) -> list[dict[str, Any]]:
        d = self._drives
        cols = [
            d.c.drive_id,
            d.c.site_id,
            d.c.web_url,
            d.c.delta_status,
            d.c.delta_synced_at,
            sa.case(
                (d.c.walk_started_at.is_(None), "never"),
                (sa.or_(d.c.walk_finished_at.is_(None), d.c.walk_finished_at < d.c.walk_started_at), "running"),
                (d.c.walk_error.is_not(None), "failed"),
                else_="ok",
            ).label("walk_state"),
            d.c.walk_started_at,
            d.c.walk_finished_at,
            d.c.walk_error,
            d.c.walk_stats,
            d.c.binding_version,
        ]
        with self._engine.connect() as conn:
            return [
                dict(r)
                for r in conn.execute(
                    sa.select(*cols).where(d.c.connection_id == connection_id).order_by(d.c.drive_id)
                ).mappings()
            ]

    def acl_counts(self, connection_id: str) -> dict[str, dict[str, int]]:
        s = self._sets
        stmt = (
            sa.select(s.c.drive_id, s.c.status, s.c.last_attempt_status, sa.func.count())
            .where(s.c.connection_id == connection_id)
            .group_by(s.c.drive_id, s.c.status, s.c.last_attempt_status)
        )
        counts: dict[str, dict[str, int]] = {}
        with self._engine.connect() as conn:
            for drive_id, status, attempt, n in conn.execute(stmt):
                per = counts.setdefault(drive_id, {"ok": 0, "partial": 0, "error": 0, "last_read_failed": 0})
                per[status] = per.get(status, 0) + int(n)
                if attempt == "failed":
                    per["last_read_failed"] += int(n)
        return counts

    def exclusion_counts(self, connection_id: str) -> dict[str, Any]:
        sql = sa.text(
            "SELECT x.reason, x.entry_kind, count(*) AS entries, count(DISTINCT s.id) AS sets "
            "FROM sp_acl_entry_exclusions x "
            "JOIN sp_acl_sets s ON s.id = x.acl_set_id AND s.version = x.version "
            "WHERE s.connection_id = :cid GROUP BY x.reason, x.entry_kind"
        )
        redeemers = sa.text(
            "SELECT count(DISTINCT s.id) AS items, count(DISTINCT r.redeemer) AS redeemers, "
            "(SELECT count(DISTINCT b.corpus_file_id) FROM sp_file_bindings b WHERE b.acl_set_id IN ("
            "SELECT s2.id FROM sp_acl_entry_exclusions x2 "
            "JOIN sp_acl_sets s2 ON s2.id = x2.acl_set_id AND s2.version = x2.version "
            "WHERE s2.connection_id = :cid AND x2.reason = 'redeemed_link') AND b.binding_state = 'verified') AS files "
            "FROM sp_acl_entry_exclusions x "
            "JOIN sp_acl_sets s ON s.id = x.acl_set_id AND s.version = x.version "
            "CROSS JOIN LATERAL jsonb_array_elements_text(COALESCE(x.redeemer_ids, '[]'::jsonb)) AS r(redeemer) "
            "WHERE s.connection_id = :cid AND x.reason = 'redeemed_link'"
        )
        hidden = sa.text(
            "SELECT count(*) FROM sp_acl_set_principals p "
            "JOIN sp_acl_sets s ON s.id = p.acl_set_id AND s.version = p.version "
            "JOIN sp_site_group_snapshots g ON g.connection_id = s.connection_id "
            "AND p.principal_ref = g.site_id || '|' || g.group_id "
            "WHERE s.connection_id = :cid AND p.principal_kind = 'sp_site_group' AND g.status = 'forbidden'"
        )
        ignored: dict[str, dict[str, int]] = {}
        with self._engine.connect() as conn:
            for reason, entry_kind, entries, _sets in conn.execute(sql, {"cid": connection_id}):
                if reason == "redeemed_link":
                    continue
                ignored.setdefault(reason, {})[entry_kind] = int(entries)
            red = conn.execute(redeemers, {"cid": connection_id}).mappings().one()
            hidden_entries = int(conn.execute(hidden, {"cid": connection_id}).scalar_one() or 0)
        return {
            "ignored_entries": ignored,
            "hidden_membership_entries": hidden_entries,
            "ignored_total": sum(sum(v.values()) for v in ignored.values()) + hidden_entries,
            "redeemed_link_items": int(red["items"] or 0),
            "redeemed_link_files": int(red["files"] or 0),
            "redeemed_link_redeemers": int(red["redeemers"] or 0),
        }

    def binding_counts(self, connection_id: str) -> dict[str, dict[str, int]]:
        b = self._bindings
        stmt = (
            sa.select(b.c.drive_id, b.c.binding_state, sa.func.count())
            .where(b.c.connection_id == connection_id)
            .group_by(b.c.drive_id, b.c.binding_state)
        )
        counts: dict[str, dict[str, int]] = {}
        with self._engine.connect() as conn:
            for drive_id, state, n in conn.execute(stmt):
                counts.setdefault(drive_id, {"verified": 0, "unverified": 0})[state] = int(n)
        return counts
