from __future__ import annotations

import json
import secrets
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

BROWSER_LOCK_KEY = 73162306
BROWSER_BUSY_SQL = (
    "SELECT 1 FROM artifact_previews WHERE status = 'running' AND lease_until > now() "
    "UNION ALL SELECT 1 FROM data_app_screenshots WHERE status = 'running' AND lease_until > now() LIMIT 1"
)

_COLUMNS = (
    "artifact_id, version_number, status, reason, outcome, attempts, lease_token, lease_until, run_after, "
    "cover_key, cover_sha256, queued_at, started_at, finished_at"
)

PENDING = ("queued", "running")
REQUEUEABLE_SQL = (
    "(pv.status IN ('deleted', 'cancelled', 'superseded') "
    "OR (pv.status = 'skipped' AND COALESCE(pv.outcome, '') NOT IN ('skipped_mcp_data', 'skipped_time_bound_data')))"
)

RENDERED_LATERAL_SQL = """
LEFT JOIN LATERAL (
  SELECT pr.cover_key AS preview_cover_key, pr.cover_sha256 AS preview_cover_sha256,
         pr.data_generation AS preview_data_generation, pr.data_mode AS preview_data_mode,
         pr.data_identity_user_id AS preview_data_identity_user_id,
         pr.public_snapshot_allowed AS preview_public_snapshot_allowed, pr.data_tables AS preview_data_tables
    FROM artifact_previews pr
   WHERE pr.artifact_id = {alias}.id AND pr.status = 'done' AND pr.cover_key IS NOT NULL
     AND (pr.version_number = {alias}.head_version
          OR (pr.version_number < {alias}.head_version
              AND pr.queries_hash IS NOT DISTINCT FROM (
                SELECT qv.queries_hash FROM artifact_versions qv
                 WHERE qv.artifact_id = {alias}.id AND qv.number = {alias}.head_version)
              AND EXISTS (
                SELECT 1 FROM artifact_previews pq
                 WHERE pq.artifact_id = {alias}.id AND pq.version_number = {alias}.head_version
                   AND pq.status IN ('queued', 'running'))))
   ORDER BY pr.version_number DESC
   LIMIT 1
) rendered ON TRUE
"""


def rendered_lateral(alias: str) -> str:
    return RENDERED_LATERAL_SQL.format(alias=alias)


def _row(r: Any) -> dict[str, Any]:
    m = dict(r._mapping)
    for key in ("lease_until", "run_after", "queued_at", "started_at", "finished_at"):
        m[key] = m[key].isoformat() if m.get(key) is not None else None
    return m


class ArtifactPreviewsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def enqueue(self, artifact_id: str, version_number: int, reason: str) -> bool:
        with self._engine.begin() as conn:
            return self.enqueue_in(conn, artifact_id, version_number, reason)

    def enqueue_in(self, conn: Connection, artifact_id: str, version_number: int, reason: str) -> bool:
        conn.execute(
            sa.text(
                "UPDATE artifact_previews SET status = 'superseded', outcome = 'superseded', lease_token = NULL, "
                "lease_until = NULL, finished_at = now() "
                "WHERE artifact_id = :a AND version_number < :n AND status IN ('queued', 'running')"
            ),
            {"a": artifact_id, "n": int(version_number)},
        )
        inserted = conn.execute(
            sa.text(
                "INSERT INTO artifact_previews AS pv (artifact_id, version_number, status, reason) "
                "VALUES (:a, :n, 'queued', :r) "
                "ON CONFLICT (artifact_id, version_number) DO UPDATE SET status = 'queued', reason = EXCLUDED.reason, "
                "outcome = NULL, attempts = 0, lease_token = NULL, lease_until = NULL, run_after = NULL, "
                "cover_key = NULL, cover_sha256 = NULL, data_generation = NULL, data_mode = NULL, "
                "data_identity_user_id = NULL, public_snapshot_allowed = NULL, data_tables = NULL, queries_hash = NULL, "
                "queued_at = now(), started_at = NULL, finished_at = NULL "
                f"WHERE {REQUEUEABLE_SQL} "
                "RETURNING 1"
            ),
            {"a": artifact_id, "n": int(version_number), "r": reason},
        ).fetchone()
        return inserted is not None

    def claim(self, *, lease_s: int, max_attempts: int) -> dict[str, Any] | None:
        token = secrets.token_hex(16)
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(:k)"), {"k": BROWSER_LOCK_KEY})
            busy = conn.execute(sa.text(BROWSER_BUSY_SQL)).fetchone()
            if busy is not None:
                return None
            row = conn.execute(
                sa.text(
                    "UPDATE artifact_previews SET status = 'running', lease_token = :t, attempts = attempts + 1, "
                    "lease_until = now() + make_interval(secs => :l), started_at = now(), run_after = NULL "
                    "WHERE (artifact_id, version_number) = ("
                    "SELECT artifact_id, version_number FROM artifact_previews "
                    "WHERE ((status = 'queued' AND (run_after IS NULL OR run_after <= now())) "
                    "OR (status = 'running' AND lease_until <= now())) AND attempts < :m "
                    "ORDER BY (reason = 'new_version') DESC, queued_at FOR UPDATE SKIP LOCKED LIMIT 1) "
                    f"RETURNING {_COLUMNS}"
                ),
                {"t": token, "l": int(lease_s), "m": int(max_attempts)},
            ).fetchone()
        return _row(row) if row is not None else None

    def has_due(self, *, max_attempts: int) -> bool:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT 1 FROM artifact_previews "
                    "WHERE ((status = 'queued' AND (run_after IS NULL OR run_after <= now())) "
                    "OR (status = 'running' AND lease_until <= now())) AND attempts < :m LIMIT 1"
                ),
                {"m": int(max_attempts)},
            ).fetchone()
        return row is not None

    def get(self, artifact_id: str, version_number: int) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(f"SELECT {_COLUMNS} FROM artifact_previews WHERE artifact_id = :a AND version_number = :n"),
                {"a": artifact_id, "n": int(version_number)},
            ).fetchone()
        return _row(row) if row is not None else None

    def lease_holds(self, artifact_id: str, version_number: int, token: str) -> bool:
        if not token:
            return False
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT 1 FROM artifact_previews WHERE artifact_id = :a AND version_number = :n "
                    "AND status = 'running' AND lease_token = :t AND lease_until > now()"
                ),
                {"a": artifact_id, "n": int(version_number), "t": token},
            ).fetchone()
        return row is not None

    def lock_lease_in(self, conn: Connection, artifact_id: str, version_number: int, token: str) -> bool:
        row = conn.execute(
            sa.text(
                "SELECT 1 FROM artifact_previews WHERE artifact_id = :a AND version_number = :n "
                "AND status = 'running' AND lease_token = :t AND lease_until > now() FOR UPDATE"
            ),
            {"a": artifact_id, "n": int(version_number), "t": token},
        ).fetchone()
        return row is not None

    def close(self, artifact_id: str, version_number: int, token: str, *, status: str, outcome: str) -> bool:
        with self._engine.begin() as conn:
            return bool(
                conn.execute(
                    sa.text(
                        "UPDATE artifact_previews SET status = :s, outcome = :o, lease_token = NULL, "
                        "lease_until = NULL, finished_at = now() "
                        "WHERE artifact_id = :a AND version_number = :n AND status = 'running' AND lease_token = :t"
                    ),
                    {"a": artifact_id, "n": int(version_number), "t": token, "s": status, "o": outcome},
                ).rowcount
            )

    def release(self, artifact_id: str, version_number: int, token: str, *, delay_s: int) -> bool:
        with self._engine.begin() as conn:
            return bool(
                conn.execute(
                    sa.text(
                        "UPDATE artifact_previews SET status = 'queued', attempts = GREATEST(attempts - 1, 0), "
                        "lease_token = NULL, lease_until = NULL, started_at = NULL, "
                        "run_after = now() + make_interval(secs => :d) "
                        "WHERE artifact_id = :a AND version_number = :n AND status = 'running' AND lease_token = :t"
                    ),
                    {"a": artifact_id, "n": int(version_number), "t": token, "d": int(delay_s)},
                ).rowcount
            )

    def retry(
        self, artifact_id: str, version_number: int, token: str, *, outcome: str, delay_s: int, max_attempts: int
    ) -> str | None:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "UPDATE artifact_previews SET "
                    "status = CASE WHEN attempts >= :m THEN 'failed' ELSE 'queued' END, outcome = :o, "
                    "lease_token = NULL, lease_until = NULL, "
                    "run_after = CASE WHEN attempts >= :m THEN NULL ELSE now() + make_interval(secs => :d) END, "
                    "finished_at = CASE WHEN attempts >= :m THEN now() ELSE NULL END "
                    "WHERE artifact_id = :a AND version_number = :n AND status = 'running' AND lease_token = :t "
                    "RETURNING status"
                ),
                {
                    "a": artifact_id,
                    "n": int(version_number),
                    "t": token,
                    "o": outcome,
                    "d": int(delay_s),
                    "m": int(max_attempts),
                },
            ).fetchone()
        return str(row[0]) if row is not None else None

    def complete_in(
        self,
        conn: Connection,
        artifact_id: str,
        version_number: int,
        token: str,
        *,
        cover_key: str,
        cover_sha256: str,
        authority: dict[str, Any],
    ) -> list[str]:
        conn.execute(
            sa.text(
                "UPDATE artifact_previews SET status = 'done', outcome = 'rendered', cover_key = :k, "
                "cover_sha256 = :h, data_generation = :dg, data_mode = :dm, data_identity_user_id = :di, "
                "public_snapshot_allowed = :dp, data_tables = CAST(:dt AS jsonb), queries_hash = :qh, "
                "lease_token = NULL, lease_until = NULL, finished_at = now() "
                "WHERE artifact_id = :a AND version_number = :n AND status = 'running' AND lease_token = :t"
            ),
            {
                "a": artifact_id,
                "n": int(version_number),
                "t": token,
                "k": cover_key,
                "h": cover_sha256,
                "dg": int(authority["data_generation"]),
                "dm": str(authority["data_mode"]),
                "di": authority.get("data_identity_user_id"),
                "dp": bool(authority["public_snapshot_allowed"]),
                "dt": json.dumps(dict(authority.get("data_tables") or {})),
                "qh": authority.get("queries_hash"),
            },
        )
        return [
            str(k)
            for k in conn.execute(
                sa.text(
                    "UPDATE artifact_previews SET status = 'deleted', outcome = 'replaced', finished_at = now() "
                    "WHERE artifact_id = :a AND version_number < :n AND status = 'done' AND cover_key IS NOT NULL "
                    "RETURNING cover_key"
                ),
                {"a": artifact_id, "n": int(version_number)},
            ).scalars()
            if k
        ]

    def revoke_in(
        self, conn: Connection, artifact_id: str, outcome: str, *, version_number: int | None = None
    ) -> list[str]:
        scope = "artifact_id = :a" + ("" if version_number is None else " AND version_number = :n")
        params: dict[str, Any] = {"a": artifact_id, "o": outcome}
        if version_number is not None:
            params["n"] = int(version_number)
        conn.execute(
            sa.text(
                "UPDATE artifact_previews SET status = 'cancelled', outcome = :o, lease_token = NULL, "
                f"lease_until = NULL, finished_at = now() WHERE {scope} AND status IN ('queued', 'running')"
            ),
            params,
        )
        return [
            str(k)
            for k in conn.execute(
                sa.text(
                    "UPDATE artifact_previews SET status = 'deleted', outcome = :o, finished_at = now() "
                    f"WHERE {scope} AND status = 'done' AND cover_key IS NOT NULL RETURNING cover_key"
                ),
                params,
            ).scalars()
            if k
        ]

    def keys_in(self, conn: Connection, artifact_id: str) -> list[str]:
        return [
            str(k)
            for k in conn.execute(
                sa.text("SELECT cover_key FROM artifact_previews WHERE artifact_id = :a AND cover_key IS NOT NULL"),
                {"a": artifact_id},
            ).scalars()
            if k
        ]

    def rendered_for(self, artifact_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT rendered.* FROM artifacts a {rendered_lateral('a')} WHERE a.id = :a"),
                    {"a": artifact_id},
                )
                .mappings()
                .fetchone()
            )
        if row is None or not row.get("preview_cover_key"):
            return None
        return dict(row)

    def missing_heads(self, *, limit: int, recent_s: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT a.id AS artifact_id, a.head_version AS version_number, "
                        "(hv.finalized_at IS NOT NULL AND hv.finalized_at > now() - make_interval(secs => :r)) AS recent "
                        "FROM artifacts a "
                        "JOIN artifact_versions hv ON hv.artifact_id = a.id AND hv.number = a.head_version "
                        "LEFT JOIN artifact_previews pv ON pv.artifact_id = a.id AND pv.version_number = a.head_version "
                        "WHERE a.status <> 'trashed' AND a.import_state IS NULL AND hv.state = 'live' "
                        "AND a.origin <> 'brain' AND a.cover_key IS NULL AND hv.cover_key IS NULL "
                        "AND COALESCE(a.data_mode, 'none') IN ('none', 'shared') "
                        "AND NOT (a.password_hash IS NOT NULL AND a.visibility = 'public') "
                        f"AND (pv.artifact_id IS NULL OR {REQUEUEABLE_SQL}) "
                        "ORDER BY hv.finalized_at DESC NULLS LAST, a.id LIMIT :l"
                    ),
                    {"l": int(limit), "r": int(recent_s)},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def backfill_queued_since(self, seconds: int) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text(
                        "SELECT count(*) FROM artifact_previews WHERE reason = 'backfill' "
                        "AND queued_at > now() - make_interval(secs => :s)"
                    ),
                    {"s": int(seconds)},
                ).scalar_one()
            )

    def fail_exhausted(self, *, max_attempts: int) -> int:
        with self._engine.begin() as conn:
            return int(
                conn.execute(
                    sa.text(
                        "UPDATE artifact_previews SET status = 'failed', outcome = COALESCE(outcome, 'lease_expired'), "
                        "lease_token = NULL, lease_until = NULL, finished_at = now() "
                        "WHERE status = 'running' AND lease_until <= now() AND attempts >= :m"
                    ),
                    {"m": int(max_attempts)},
                ).rowcount
            )

    def cancel_pending(self, outcome: str) -> int:
        with self._engine.begin() as conn:
            return int(
                conn.execute(
                    sa.text(
                        "UPDATE artifact_previews SET status = 'cancelled', outcome = :o, lease_token = NULL, "
                        "lease_until = NULL, finished_at = now() WHERE status = 'queued'"
                    ),
                    {"o": outcome},
                ).rowcount
            )

    def retry_failed(self, *, limit: int) -> dict[str, int]:
        eligible = (
            "FROM artifact_previews pv JOIN artifacts a ON a.id = pv.artifact_id "
            "JOIN artifact_versions hv ON hv.artifact_id = a.id AND hv.number = pv.version_number "
            "WHERE pv.status = 'failed' AND pv.version_number = a.head_version "
            "AND a.status <> 'trashed' AND a.import_state IS NULL AND hv.state = 'live' "
            "AND COALESCE(a.data_mode, 'none') IN ('none', 'shared') "
            "AND NOT (a.password_hash IS NOT NULL AND a.visibility = 'public')"
        )
        with self._engine.begin() as conn:
            requeued = conn.execute(
                sa.text(
                    "UPDATE artifact_previews SET status = 'queued', outcome = NULL, attempts = 0, "
                    "lease_token = NULL, lease_until = NULL, run_after = NULL, queued_at = now(), "
                    "started_at = NULL, finished_at = NULL "
                    "WHERE (artifact_id, version_number) IN ("
                    f"SELECT pv.artifact_id, pv.version_number {eligible} "
                    "ORDER BY pv.finished_at NULLS FIRST, pv.artifact_id "
                    "FOR UPDATE OF pv SKIP LOCKED LIMIT :l) AND status = 'failed'"
                ),
                {"l": int(limit)},
            ).rowcount
            remaining = conn.execute(sa.text(f"SELECT count(*) {eligible}")).scalar_one()
        return {"requeued": int(requeued or 0), "remaining": int(remaining or 0)}

    def queue_stats(self) -> dict[str, Any]:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT count(*) FILTER (WHERE status = 'queued') AS queued, "
                    "count(*) FILTER (WHERE status = 'running') AS running, "
                    "EXTRACT(EPOCH FROM now() - min(queued_at) FILTER (WHERE status = 'queued')) AS oldest "
                    "FROM artifact_previews WHERE status IN ('queued', 'running')"
                )
            ).one()
        return {
            "queued": int(row.queued or 0),
            "running": int(row.running or 0),
            "oldest_queued_age_s": float(row.oldest) if row.oldest is not None else None,
        }
