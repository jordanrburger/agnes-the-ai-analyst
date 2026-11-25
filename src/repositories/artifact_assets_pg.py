from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.artifacts.errors import UnknownAsset

COLUMNS = (
    "artifact_id, sha256, generation, size, media_type, media_class, state, object_key, filename, created_by, "
    "created_at, unused_since, uploaded_at, upload_expires_at"
)

_HAS_REFS = "EXISTS (SELECT 1 FROM artifact_asset_refs r WHERE r.artifact_id = a.artifact_id AND r.sha256 = a.sha256)"
_LIVE_LEASE = (
    "EXISTS (SELECT 1 FROM artifact_asset_leases l WHERE l.artifact_id = a.artifact_id "
    "AND l.sha256 = a.sha256 AND l.expires_at > :now)"
)


def object_key(artifact_id: str, sha256: str, generation: int) -> str:
    return f"artifacts/{artifact_id}/assets/{sha256}/{generation}"


def asset_prefix(artifact_id: str) -> str:
    return f"artifacts/{artifact_id}/assets/"


def is_asset_key(key: str) -> bool:
    parts = key.split("/")
    return len(parts) >= 4 and parts[0] == "artifacts" and parts[2] == "assets"


def _now(value: datetime | None) -> datetime:
    return value if value is not None else datetime.now(UTC)


class ArtifactAssetsPgRepository:
    def __init__(self, engine: Engine):
        self.engine = engine

    def _lock_artifact(self, conn: Connection, artifact_id: str) -> str | None:
        row = conn.execute(
            sa.text("SELECT status FROM artifacts WHERE id = :id FOR UPDATE"), {"id": artifact_id}
        ).first()
        return None if row is None else str(row[0])

    def _row(self, conn: Connection, artifact_id: str, sha256: str, *, lock: bool = False) -> dict[str, Any] | None:
        suffix = " FOR UPDATE" if lock else ""
        row = (
            conn.execute(
                sa.text(f"SELECT {COLUMNS} FROM artifact_assets WHERE artifact_id = :a AND sha256 = :s{suffix}"),
                {"a": artifact_id, "s": sha256},
            )
            .mappings()
            .first()
        )
        return None if row is None else dict(row)

    def _run_guard(self, conn: Connection, guard: Callable[[Connection], None]) -> None:
        from src.db_pg import bound_connection

        with bound_connection(conn):
            guard(conn)

    def _next_generation(self, conn: Connection) -> int:
        return int(conn.execute(sa.text("SELECT nextval('artifact_asset_generation_seq')")).scalar_one())

    def _lease(self, conn: Connection, artifact_id: str, sha256: str, holder: str, expires_at: datetime) -> None:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_asset_leases (artifact_id, sha256, holder, expires_at) "
                "VALUES (:a, :s, :h, :e) ON CONFLICT (artifact_id, sha256, holder) "
                "DO UPDATE SET expires_at = GREATEST(artifact_asset_leases.expires_at, EXCLUDED.expires_at)"
            ),
            {"a": artifact_id, "s": sha256, "h": holder, "e": expires_at},
        )

    def _enqueue(self, conn: Connection, artifact_id: str | None, keys: list[str]) -> None:
        rows = [{"id": f"pbd_{uuid4().hex[:16]}", "key": key, "pid": artifact_id} for key in keys if key]
        if rows:
            conn.execute(
                sa.text("INSERT INTO artifact_blob_deletions (id, object_key, artifact_id) VALUES (:id, :key, :pid)"),
                rows,
            )

    def reserve(
        self,
        artifact_id: str,
        sha256: str,
        *,
        size: int,
        media_type: str,
        media_class: str,
        filename: str | None,
        actor: str | None,
        holder: str,
        max_bytes: int,
        max_count: int,
        pending_ttl_s: int,
        lease_ttl_s: int,
        now: datetime | None = None,
        guard: Callable[[Connection], None] | None = None,
    ) -> tuple[str, dict[str, Any] | None]:
        now = _now(now)
        with self.engine.begin() as conn:
            status = self._lock_artifact(conn, artifact_id)
            if status is not None and guard is not None:
                self._run_guard(conn, guard)
            if status is None:
                return "missing_artifact", None
            if status == "trashed":
                return "trashed", None
            existing = self._row(conn, artifact_id, sha256, lock=True)
            if existing is not None:
                if existing["state"] == "ready":
                    self._lease(conn, artifact_id, sha256, holder, now + timedelta(seconds=lease_ttl_s))
                    if existing["unused_since"] is not None:
                        conn.execute(
                            sa.text(
                                "UPDATE artifact_assets SET unused_since = :now "
                                "WHERE artifact_id = :artifact AND sha256 = :sha"
                            ),
                            {"now": now, "artifact": artifact_id, "sha": sha256},
                        )
                        existing = {**existing, "unused_since": now}
                    return "ready", existing
                if existing["state"] == "deleting":
                    return "deleting", existing
                expires = existing["upload_expires_at"]
                if expires is not None and expires > now:
                    return "in_progress", existing
                generation = self._next_generation(conn)
                key = object_key(artifact_id, sha256, generation)
                self._enqueue(conn, artifact_id, [existing["object_key"]])
                row = (
                    conn.execute(
                        sa.text(
                            "UPDATE artifact_assets SET generation = :g, object_key = :k, created_by = :u, "
                            "filename = :f, media_type = :mt, media_class = :mc, upload_expires_at = :e "
                            "WHERE artifact_id = :a AND sha256 = :s RETURNING " + COLUMNS
                        ),
                        {
                            "g": generation,
                            "k": key,
                            "u": actor,
                            "f": filename,
                            "mt": media_type,
                            "mc": media_class,
                            "e": now + timedelta(seconds=pending_ttl_s),
                            "a": artifact_id,
                            "s": sha256,
                        },
                    )
                    .mappings()
                    .one()
                )
                return "takeover", dict(row)
            used = (
                conn.execute(
                    sa.text(
                        "SELECT count(*) AS n, COALESCE(sum(size), 0) AS total FROM artifact_assets "
                        "WHERE artifact_id = :a"
                    ),
                    {"a": artifact_id},
                )
                .mappings()
                .one()
            )
            if int(used["n"]) + 1 > max_count:
                return "over_count", None
            if int(used["total"]) + size > max_bytes:
                return "over_bytes", None
            generation = self._next_generation(conn)
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO artifact_assets (artifact_id, sha256, generation, size, media_type, media_class, "
                        "state, object_key, filename, created_by, upload_expires_at) "
                        "VALUES (:a, :s, :g, :size, :mt, :mc, 'pending', :k, :f, :u, :e) RETURNING " + COLUMNS
                    ),
                    {
                        "a": artifact_id,
                        "s": sha256,
                        "g": generation,
                        "size": size,
                        "mt": media_type,
                        "mc": media_class,
                        "k": object_key(artifact_id, sha256, generation),
                        "f": filename,
                        "u": actor,
                        "e": now + timedelta(seconds=pending_ttl_s),
                    },
                )
                .mappings()
                .one()
            )
            return "created", dict(row)

    def finalize(
        self,
        artifact_id: str,
        sha256: str,
        generation: int,
        *,
        holder: str,
        lease_ttl_s: int,
        now: datetime | None = None,
        guard: Callable[[Connection], None] | None = None,
    ) -> dict[str, Any] | None:
        now = _now(now)
        with self.engine.begin() as conn:
            if self._lock_artifact(conn, artifact_id) is None:
                return None
            if guard is not None:
                self._run_guard(conn, guard)
            row = (
                conn.execute(
                    sa.text(
                        "UPDATE artifact_assets a SET state = 'ready', uploaded_at = :now, upload_expires_at = NULL, "
                        f"unused_since = CASE WHEN {_HAS_REFS} THEN NULL ELSE :now END "
                        "WHERE a.artifact_id = :a AND a.sha256 = :s AND a.state = 'pending' AND a.generation = :g "
                        "RETURNING " + ", ".join(f"a.{c.strip()}" for c in COLUMNS.split(","))
                    ),
                    {"a": artifact_id, "s": sha256, "g": generation, "now": now},
                )
                .mappings()
                .first()
            )
            if row is None:
                return None
            self._lease(conn, artifact_id, sha256, holder, now + timedelta(seconds=lease_ttl_s))
            return dict(row)

    def abort(self, artifact_id: str, sha256: str, generation: int) -> str:
        key = object_key(artifact_id, sha256, generation)
        with self.engine.begin() as conn:
            self._lock_artifact(conn, artifact_id)
            conn.execute(
                sa.text(
                    "DELETE FROM artifact_assets WHERE artifact_id = :a AND sha256 = :s "
                    "AND state = 'pending' AND generation = :g"
                ),
                {"a": artifact_id, "s": sha256, "g": generation},
            )
            kept = conn.execute(sa.text("SELECT 1 FROM artifact_assets WHERE object_key = :k"), {"k": key}).first()
            if kept is not None:
                return "kept"
            self._enqueue(conn, artifact_id, [key])
            return "released"

    def get(self, artifact_id: str, sha256: str) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            return self._row(conn, artifact_id, sha256)

    def list_ready(self, artifact_id: str, *, after: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {COLUMNS} FROM artifact_assets WHERE artifact_id = :a AND state = 'ready' "
                        "AND (CAST(:after AS text) IS NULL OR sha256 > :after) ORDER BY sha256 LIMIT :limit"
                    ),
                    {"a": artifact_id, "after": after, "limit": max(1, int(limit))},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def usage(self, artifact_id: str) -> dict[str, int]:
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT count(*) AS n, COALESCE(sum(size), 0) AS total FROM artifact_assets "
                        "WHERE artifact_id = :a"
                    ),
                    {"a": artifact_id},
                )
                .mappings()
                .one()
            )
        return {"count": int(row["n"]), "bytes": int(row["total"])}

    def ref_count(self, artifact_id: str, sha256: str) -> int:
        with self.engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text("SELECT count(*) FROM artifact_asset_refs WHERE artifact_id = :a AND sha256 = :s"),
                    {"a": artifact_id, "s": sha256},
                ).scalar()
                or 0
            )

    def mark_unused(
        self,
        artifact_id: str,
        sha256: str,
        *,
        now: datetime | None = None,
        guard: Callable[[Connection], None] | None = None,
    ) -> tuple[str, dict[str, Any] | None]:
        now = _now(now)
        with self.engine.begin() as conn:
            if self._lock_artifact(conn, artifact_id) is None:
                return "missing", None
            if guard is not None:
                self._run_guard(conn, guard)
            row = self._row(conn, artifact_id, sha256, lock=True)
            if row is None:
                return "missing", None
            if row["state"] != "ready":
                return "not_ready", row
            refs = conn.execute(
                sa.text("SELECT 1 FROM artifact_asset_refs WHERE artifact_id = :a AND sha256 = :s LIMIT 1"),
                {"a": artifact_id, "s": sha256},
            ).first()
            if refs is not None:
                return "in_use", row
            conn.execute(
                sa.text("DELETE FROM artifact_asset_leases WHERE artifact_id = :a AND sha256 = :s"),
                {"a": artifact_id, "s": sha256},
            )
            updated = (
                conn.execute(
                    sa.text(
                        "UPDATE artifact_assets SET unused_since = :now WHERE artifact_id = :a AND sha256 = :s "
                        "RETURNING " + COLUMNS
                    ),
                    {"a": artifact_id, "s": sha256, "now": now},
                )
                .mappings()
                .one()
            )
            return "marked", dict(updated)

    def candidates(self, cutoff: datetime, now: datetime, limit: int) -> list[tuple[str, str]]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT a.artifact_id, a.sha256 FROM artifact_assets a "
                    f"WHERE a.state = 'ready' AND a.unused_since IS NOT NULL AND a.unused_since < :cutoff "
                    f"AND NOT {_HAS_REFS} AND NOT {_LIVE_LEASE} ORDER BY a.unused_since LIMIT :limit"
                ),
                {"cutoff": cutoff, "now": now, "limit": max(1, int(limit))},
            ).all()
        return [(str(r[0]), str(r[1])) for r in rows]

    def claim_for_delete(self, artifact_id: str, sha256: str, cutoff: datetime, now: datetime) -> dict[str, Any] | None:
        with self.engine.begin() as conn:
            if self._lock_artifact(conn, artifact_id) is None:
                return None
            row = (
                conn.execute(
                    sa.text(
                        "UPDATE artifact_assets a SET state = 'deleting' "
                        "WHERE a.artifact_id = :a AND a.sha256 = :s AND a.state = 'ready' "
                        "AND a.unused_since IS NOT NULL AND a.unused_since < :cutoff "
                        f"AND NOT {_HAS_REFS} AND NOT {_LIVE_LEASE} "
                        "RETURNING " + ", ".join(f"a.{c.strip()}" for c in COLUMNS.split(","))
                    ),
                    {"a": artifact_id, "s": sha256, "cutoff": cutoff, "now": now},
                )
                .mappings()
                .first()
            )
            if row is None:
                return None
            self._enqueue(conn, artifact_id, [row["object_key"]])
            return dict(row)

    def deleting(self, limit: int) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {COLUMNS} FROM artifact_assets WHERE state = 'deleting' ORDER BY created_at LIMIT :n"
                    ),
                    {"n": max(1, int(limit))},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def finish_deleting(self, artifact_id: str, sha256: str, generation: int) -> bool:
        with self.engine.begin() as conn:
            if self._lock_artifact(conn, artifact_id) is None:
                return False
            return bool(
                conn.execute(
                    sa.text(
                        "DELETE FROM artifact_assets WHERE artifact_id = :a AND sha256 = :s "
                        "AND state = 'deleting' AND generation = :g"
                    ),
                    {"a": artifact_id, "s": sha256, "g": generation},
                ).rowcount
            )

    def expire_pending(self, now: datetime, limit: int) -> list[dict[str, Any]]:
        with self.engine.begin() as conn:
            candidates = conn.execute(
                sa.text(
                    "SELECT artifact_id, sha256 FROM artifact_assets WHERE state = 'pending' "
                    "AND upload_expires_at < :now ORDER BY upload_expires_at LIMIT :n"
                ),
                {"now": now, "n": max(1, int(limit))},
            ).all()
        expired: list[dict[str, Any]] = []
        for artifact_id, sha256 in candidates:
            with self.engine.begin() as conn:
                if self._lock_artifact(conn, str(artifact_id)) is None:
                    continue
                row = (
                    conn.execute(
                        sa.text(
                            "DELETE FROM artifact_assets WHERE artifact_id = :a AND sha256 = :s "
                            f"AND state = 'pending' AND upload_expires_at < :now RETURNING {COLUMNS}"
                        ),
                        {"a": artifact_id, "s": sha256, "now": now},
                    )
                    .mappings()
                    .first()
                )
                if row is None:
                    continue
                self._enqueue(conn, str(artifact_id), [row["object_key"]])
                expired.append(dict(row))
        return expired

    def present_keys(self, keys: list[str]) -> set[str]:
        if not keys:
            return set()
        with self.engine.connect() as conn:
            return {
                str(r)
                for r in conn.execute(
                    sa.text("SELECT object_key FROM artifact_assets WHERE object_key = ANY(:keys)"),
                    {"keys": list(keys)},
                ).scalars()
            }

    def abandon_pending(
        self,
        artifact_id: str,
        sha256: str,
        generation: int,
        guard: Callable[[Connection], None],
        now: datetime | None = None,
    ) -> bool:
        now = _now(now)
        with self.engine.begin() as conn:
            if self._lock_artifact(conn, artifact_id) is None:
                return False
            self._run_guard(conn, guard)
            result = conn.execute(
                sa.text(
                    "UPDATE artifact_assets SET upload_expires_at = :now WHERE artifact_id = :a AND sha256 = :s "
                    "AND state = 'pending' AND generation = :g AND upload_expires_at > :now"
                ),
                {"a": artifact_id, "s": sha256, "g": generation, "now": now},
            )
            return bool(result.rowcount)

    def lease_ready(
        self, artifact_id: str, hashes: list[str], holder: str, ttl_s: int, now: datetime | None = None
    ) -> list[str]:
        now = _now(now)
        wanted = sorted(set(hashes))
        if not wanted:
            return []
        with self.engine.begin() as conn:
            self._lock_artifact(conn, artifact_id)
            rows = self._lock_rows(conn, artifact_id, wanted)
            missing = [sha for sha in wanted if sha not in rows or rows[sha]["state"] != "ready"]
            if missing:
                return missing
            for sha in wanted:
                self._lease(conn, artifact_id, sha, holder, now + timedelta(seconds=ttl_s))
        return []

    def release_lease(self, artifact_id: str, holder: str) -> int:
        with self.engine.begin() as conn:
            return int(
                conn.execute(
                    sa.text("DELETE FROM artifact_asset_leases WHERE artifact_id = :a AND holder = :h"),
                    {"a": artifact_id, "h": holder},
                ).rowcount
                or 0
            )

    def delete_expired_leases(self, now: datetime) -> int:
        with self.engine.begin() as conn:
            return int(
                conn.execute(
                    sa.text("DELETE FROM artifact_asset_leases WHERE expires_at < :now"), {"now": now}
                ).rowcount
                or 0
            )

    def _lock_rows(self, conn: Connection, artifact_id: str, hashes: list[str]) -> dict[str, dict[str, Any]]:
        if not hashes:
            return {}
        rows = (
            conn.execute(
                sa.text(
                    f"SELECT {COLUMNS} FROM artifact_assets WHERE artifact_id = :a AND sha256 = ANY(:l) "
                    "ORDER BY sha256 FOR UPDATE"
                ),
                {"a": artifact_id, "l": sorted(hashes)},
            )
            .mappings()
            .all()
        )
        return {str(r["sha256"]): dict(r) for r in rows}

    def _holder_hashes(
        self, conn: Connection, artifact_id: str, holder_kind: str, holder_id: str, revision: int | None
    ) -> set[str]:
        return {
            str(r)
            for r in conn.execute(
                sa.text(
                    "SELECT sha256 FROM artifact_asset_refs WHERE artifact_id = :a AND holder_kind = :k "
                    "AND holder_id = :h AND (CAST(:rev AS integer) IS NULL OR revision = :rev)"
                ),
                {"a": artifact_id, "k": holder_kind, "h": holder_id, "rev": revision},
            ).scalars()
        }

    def _mark_orphaned(self, conn: Connection, artifact_id: str, hashes: set[str], now: datetime) -> None:
        if not hashes:
            return
        conn.execute(
            sa.text(
                f"UPDATE artifact_assets a SET unused_since = :now WHERE a.artifact_id = :a AND a.sha256 = ANY(:l) "
                f"AND a.state = 'ready' AND NOT {_HAS_REFS}"
            ),
            {"a": artifact_id, "l": sorted(hashes), "now": now},
        )

    def ready_media_classes(self, artifact_id: str, hashes: list[str]) -> dict[str, str]:
        if not hashes:
            return {}
        with self.engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT sha256, media_class FROM artifact_assets WHERE artifact_id = :a "
                    "AND sha256 = ANY(:l) AND state = 'ready'"
                ),
                {"a": artifact_id, "l": list(hashes)},
            ).all()
        return {str(row[0]): str(row[1]) for row in rows}

    def not_ready(self, artifact_id: str, hashes: list[str]) -> list[str]:
        if not hashes:
            return []
        with self.engine.connect() as conn:
            ready = {
                str(r)
                for r in conn.execute(
                    sa.text(
                        "SELECT sha256 FROM artifact_assets WHERE artifact_id = :a AND sha256 = ANY(:l) "
                        "AND state = 'ready'"
                    ),
                    {"a": artifact_id, "l": list(hashes)},
                ).scalars()
            }
        return [h for h in hashes if h not in ready]

    def sync_holder(
        self,
        conn: Connection,
        artifact_id: str,
        holder_kind: str,
        holder_id: str,
        revision: int,
        hashes: list[str],
        *,
        strict: bool,
        now: datetime | None = None,
    ) -> list[str]:
        now = _now(now)
        self._lock_artifact(conn, artifact_id)
        wanted = sorted(set(hashes))
        existing = self._holder_hashes(conn, artifact_id, holder_kind, holder_id, revision)
        rows = self._lock_rows(conn, artifact_id, sorted(set(wanted) | existing))
        keep: list[str] = []
        for sha in wanted:
            row = rows.get(sha)
            if row is None or row["state"] != "ready":
                if strict:
                    raise UnknownAsset(
                        f"the content references an asset that is not stored or not ready: {sha[:12]}",
                        hint="upload the file first, then publish again",
                    )
                continue
            keep.append(sha)
        for sha in keep:
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_asset_refs (artifact_id, sha256, holder_kind, holder_id, revision) "
                    "VALUES (:a, :s, :k, :h, :r) ON CONFLICT DO NOTHING"
                ),
                {"a": artifact_id, "s": sha, "k": holder_kind, "h": holder_id, "r": revision},
            )
        if keep:
            conn.execute(
                sa.text(
                    "UPDATE artifact_assets SET unused_since = NULL "
                    "WHERE artifact_id = :a AND sha256 = ANY(:l) AND unused_since IS NOT NULL"
                ),
                {"a": artifact_id, "l": keep},
            )
        removed = existing - set(keep)
        if removed:
            conn.execute(
                sa.text(
                    "DELETE FROM artifact_asset_refs WHERE artifact_id = :a AND holder_kind = :k AND holder_id = :h "
                    "AND revision = :r AND sha256 = ANY(:l)"
                ),
                {"a": artifact_id, "k": holder_kind, "h": holder_id, "r": revision, "l": sorted(removed)},
            )
            self._mark_orphaned(conn, artifact_id, removed, now)
        return keep

    def release_holder(
        self,
        conn: Connection,
        artifact_id: str,
        holder_kind: str,
        holder_id: str,
        revision: int | None = None,
        *,
        now: datetime | None = None,
    ) -> int:
        now = _now(now)
        self._lock_artifact(conn, artifact_id)
        held = self._holder_hashes(conn, artifact_id, holder_kind, holder_id, revision)
        if not held:
            return 0
        self._lock_rows(conn, artifact_id, sorted(held))
        conn.execute(
            sa.text(
                "DELETE FROM artifact_asset_refs WHERE artifact_id = :a AND holder_kind = :k AND holder_id = :h "
                "AND (CAST(:rev AS integer) IS NULL OR revision = :rev)"
            ),
            {"a": artifact_id, "k": holder_kind, "h": holder_id, "rev": revision},
        )
        self._mark_orphaned(conn, artifact_id, held, now)
        return len(held)

    def prune_dangling(self, now: datetime, limit: int) -> int:
        with self.engine.connect() as conn:
            holders = conn.execute(
                sa.text(
                    "SELECT DISTINCT r.artifact_id, r.holder_kind, r.holder_id FROM artifact_asset_refs r "
                    "WHERE (r.holder_kind = 'working_copy' AND NOT EXISTS "
                    "(SELECT 1 FROM artifact_working_copies w WHERE w.id = r.holder_id)) "
                    "OR (r.holder_kind = 'comment_thread' AND NOT EXISTS "
                    "(SELECT 1 FROM artifact_comment_threads t WHERE t.id = r.holder_id)) "
                    "OR (r.holder_kind = 'comment_reply' AND NOT EXISTS "
                    "(SELECT 1 FROM artifact_comment_replies c WHERE c.id = r.holder_id)) LIMIT :n"
                ),
                {"n": max(1, int(limit))},
            ).all()
        tables = {
            "working_copy": "artifact_working_copies",
            "comment_thread": "artifact_comment_threads",
            "comment_reply": "artifact_comment_replies",
        }
        released = 0
        for artifact_id, holder_kind, holder_id in holders:
            with self.engine.begin() as conn:
                exists = conn.execute(
                    sa.text(f"SELECT 1 FROM {tables[str(holder_kind)]} WHERE id = :h"), {"h": holder_id}
                ).first()
                if exists is None:
                    released += self.release_holder(
                        conn, str(artifact_id), str(holder_kind), str(holder_id), None, now=now
                    )
        return released

    def link_comment(
        self,
        conn: Connection,
        artifact_id: str,
        holder_kind: str,
        holder_id: str,
        hashes: list[str],
        *,
        lease_holder: str,
        now: datetime | None = None,
    ) -> list[str]:
        now = _now(now)
        wanted = sorted(set(hashes))
        if not wanted:
            return []
        owned = [
            str(r)
            for r in conn.execute(
                sa.text(
                    "SELECT l.sha256 FROM artifact_asset_leases l JOIN artifact_assets a "
                    "ON a.artifact_id = l.artifact_id AND a.sha256 = l.sha256 "
                    "WHERE l.artifact_id = :a AND l.holder = :h AND l.sha256 = ANY(:l) "
                    "AND l.expires_at > :now AND a.state = 'ready' AND a.media_class = 'image'"
                ),
                {"a": artifact_id, "h": lease_holder, "l": wanted, "now": now},
            ).scalars()
        ]
        if not owned:
            return []
        return self.sync_holder(conn, artifact_id, holder_kind, holder_id, 0, owned, strict=False, now=now)

    def release_comment_thread(
        self, conn: Connection, artifact_id: str, thread_id: str, *, now: datetime | None = None
    ) -> int:
        replies = [
            str(r)
            for r in conn.execute(
                sa.text(
                    "SELECT DISTINCT r.holder_id FROM artifact_asset_refs r JOIN artifact_comment_replies c "
                    "ON c.id = r.holder_id WHERE r.artifact_id = :a AND r.holder_kind = 'comment_reply' "
                    "AND c.thread_id = :t"
                ),
                {"a": artifact_id, "t": thread_id},
            ).scalars()
        ]
        released = self.release_holder(conn, artifact_id, "comment_thread", thread_id, None, now=now)
        for reply_id in replies:
            released += self.release_holder(conn, artifact_id, "comment_reply", reply_id, None, now=now)
        return released

    def comment_image(self, artifact_id: str, thread_id: str, sha256: str) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"SELECT {', '.join(f'a.{c.strip()}' for c in COLUMNS.split(','))} FROM artifact_assets a "
                        "WHERE a.artifact_id = :a AND a.sha256 = :s AND a.state = 'ready' "
                        "AND a.media_class = 'image' AND EXISTS (SELECT 1 FROM artifact_asset_refs r "
                        "WHERE r.artifact_id = a.artifact_id AND r.sha256 = a.sha256 AND ("
                        "(r.holder_kind = 'comment_thread' AND r.holder_id = :t) OR "
                        "(r.holder_kind = 'comment_reply' AND r.holder_id IN "
                        "(SELECT c.id FROM artifact_comment_replies c WHERE c.thread_id = :t))))"
                    ),
                    {"a": artifact_id, "s": sha256, "t": thread_id},
                )
                .mappings()
                .first()
            )
        return None if row is None else dict(row)

    def ref_hashes(self, artifact_id: str, holder_id: str, revision: int) -> list[str]:
        with self.engine.connect() as conn:
            return [
                str(r)
                for r in conn.execute(
                    sa.text(
                        "SELECT sha256 FROM artifact_asset_refs WHERE artifact_id = :a AND holder_kind = 'revision' "
                        "AND holder_id = :h AND revision = :r ORDER BY sha256"
                    ),
                    {"a": artifact_id, "h": holder_id, "r": revision},
                ).scalars()
            ]

    def readable(self, artifact_id: str, sha256: str, *, page_id: str | None = None, revision: int | None = None) -> bool:
        with self.engine.connect() as conn:
            return (
                conn.execute(
                    sa.text(
                        "SELECT 1 FROM artifact_asset_refs r WHERE r.artifact_id = :a AND r.sha256 = :s "
                        "AND r.holder_kind = 'revision' "
                        "AND (CAST(:page AS text) IS NULL OR r.holder_id = :page) "
                        "AND (CAST(:rev AS integer) IS NULL OR r.revision = :rev) "
                        "AND (("
                        "r.holder_id = 'ap_' || md5('home:' || r.artifact_id) AND EXISTS (SELECT 1 FROM "
                        "artifact_versions v WHERE v.artifact_id = r.artifact_id AND v.number = r.revision "
                        "AND v.state = 'live')) OR ("
                        "r.holder_id <> 'ap_' || md5('home:' || r.artifact_id) AND EXISTS (SELECT 1 FROM "
                        "artifact_page_versions pv JOIN artifact_pages p ON p.id = pv.page_id "
                        "WHERE pv.page_id = r.holder_id AND pv.number = r.revision AND pv.state = 'live' "
                        "AND p.artifact_id = r.artifact_id AND p.trashed_at IS NULL))) LIMIT 1"
                    ),
                    {"a": artifact_id, "s": sha256, "page": page_id, "rev": revision},
                ).first()
                is not None
            )
