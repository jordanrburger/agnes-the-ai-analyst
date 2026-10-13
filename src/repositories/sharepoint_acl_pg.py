from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any, cast

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection, Engine

from src.models.sharepoint_access import (
    SpAclEntryExclusion,
    SpAclSet,
    SpAclSetPrincipal,
    SpDrive,
    SpFileBinding,
    SpSiteGroupSnapshot,
    SpWalkItem,
    SpWalkRead,
)
from src.sharepoint_access.store_types import (
    AclSetRead,
    ChangedSet,
    CommitReport,
    LeaseLost,
    WalkResult,
)

_GRAPH_PREFIX = "graph:"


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

    def acquire_drive_lease(self, connection_id: str, drive_id: str) -> int:
        d = self._drives
        stmt = (
            sa.update(d)
            .where(d.c.connection_id == connection_id, d.c.drive_id == drive_id)
            .values(
                lease_epoch=d.c.lease_epoch + 1,
                delta_status="running",
                walk_started_at=_now(),
                walk_error=None,
                walk_checkpoint=sa.null(),
            )
            .returning(d.c.lease_epoch)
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
                sa.select(d.c.lease_epoch, d.c.walk_checkpoint, d.c.delta_status).where(
                    d.c.connection_id == connection_id, d.c.drive_id == drive_id
                )
            ).one_or_none()
        if row is None:
            return None
        checkpoint = row[1] if row[2] == "running" else None
        return int(row[0]), checkpoint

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
            self._lock_fenced(conn, connection_id, drive_id, epoch)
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
            self._lock_fenced(conn, connection_id, drive_id, epoch)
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
            self._lock_fenced(conn, connection_id, drive_id, epoch)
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
            self._lock_fenced(conn, connection_id, drive_id, epoch)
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

    def _lock_fenced(self, conn: Connection, connection_id: str, drive_id: str, epoch: int) -> dict[str, Any]:
        d = self._drives
        row = (
            conn.execute(
                sa.select(d.c.lease_epoch, d.c.binding_version)
                .where(d.c.connection_id == connection_id, d.c.drive_id == drive_id)
                .with_for_update()
            )
            .mappings()
            .one_or_none()
        )
        if row is None or int(row["lease_epoch"]) != epoch:
            raise LeaseLost(f"lease on drive {drive_id} moved past epoch {epoch}")
        return dict(row)

    def fail_walk(self, connection_id: str, drive_id: str, epoch: int, error: str) -> bool:
        d = self._drives
        with self._engine.begin() as conn:
            try:
                self._lock_fenced(conn, connection_id, drive_id, epoch)
            except LeaseLost:
                return False
            conn.execute(
                sa.update(d)
                .where(d.c.connection_id == connection_id, d.c.drive_id == drive_id)
                .values(
                    delta_status="failed", walk_error=error[:2000], walk_finished_at=_now(), walk_checkpoint=sa.null()
                )
            )
            self._clear_staging(conn, connection_id, drive_id)
        return True

    def commit_walk(self, connection_id: str, drive_id: str, epoch: int, result: WalkResult) -> CommitReport:
        now = _now()
        with self._engine.begin() as conn:
            drive = self._lock_fenced(conn, connection_id, drive_id, epoch)
            binding_version = int(drive["binding_version"]) + 1
            existing = {
                row["root_item_id"]: dict(row)
                for row in conn.execute(
                    sa.select(
                        self._sets.c.id,
                        self._sets.c.root_item_id,
                        self._sets.c.version,
                        self._sets.c.principals_hash,
                        self._sets.c.status,
                    ).where(self._sets.c.connection_id == connection_id, self._sets.c.drive_id == drive_id)
                ).mappings()
            }
            ids: dict[str, int] = {}
            changed: list[ChangedSet] = []
            for read in _top_down(result.sets):
                parent_id = ids.get(read.parent_root_item_id) if read.parent_root_item_id else None
                set_id, change = self._write_set(conn, connection_id, drive_id, read, parent_id, existing, now)
                ids[read.root_item_id] = set_id
                if change is not None:
                    changed.append(change)
            bound = self._write_bindings(conn, connection_id, drive_id, result, ids, binding_version, now)
            unverified = self._unverify_unseen(conn, connection_id, drive_id, result)
            deleted = self._delete_gone_sets(conn, connection_id, drive_id, set(ids))
            d = self._drives
            conn.execute(
                sa.update(d)
                .where(d.c.connection_id == connection_id, d.c.drive_id == drive_id)
                .values(
                    site_id=result.site_id,
                    content_cursor=result.content_cursor,
                    acl_cursor=result.acl_cursor,
                    delta_status="ok",
                    delta_synced_at=now,
                    walk_finished_at=now,
                    walk_error=None,
                    binding_version=binding_version,
                    walk_stats=result.stats,
                    walk_checkpoint=sa.null(),
                )
            )
            self._clear_staging(conn, connection_id, drive_id)
        return CommitReport(
            changed=tuple(changed),
            sets_total=len(ids),
            bound=bound,
            unverified=unverified,
            deleted_sets=deleted,
        )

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
        corpus_of = dict(
            conn.execute(
                sa.text("SELECT id, corpus_id FROM corpus_files WHERE id = ANY(:ids) FOR KEY SHARE"),
                {"ids": sorted({b.corpus_file_id for b in bound})},
            ).all()
        )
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
                    "bound_at",
                )
            },
        )
        conn.execute(stmt, rows)
        return len(rows)

    def _unverify_unseen(self, conn: Connection, connection_id: str, drive_id: str, result: WalkResult) -> int:
        b = self._bindings
        seen = [x.corpus_file_id for x in result.bindings]
        stmt = sa.update(b).where(
            b.c.connection_id == connection_id,
            b.c.drive_id == drive_id,
            b.c.binding_state == "verified",
        )
        if seen:
            stmt = stmt.where(b.c.corpus_file_id.not_in(seen))
        return int(conn.execute(stmt.values(binding_state="unverified")).rowcount or 0)

    def _delete_gone_sets(self, conn: Connection, connection_id: str, drive_id: str, keep_ids: set[str]) -> int:
        s = self._sets
        stmt = sa.delete(s).where(s.c.connection_id == connection_id, s.c.drive_id == drive_id)
        if keep_ids:
            stmt = stmt.where(s.c.root_item_id.not_in(sorted(keep_ids)))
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
