from __future__ import annotations

import json
import secrets
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.repositories.artifact_previews_pg import BROWSER_BUSY_SQL, BROWSER_LOCK_KEY

_APP_LOCK_SPACE = 7

_COLUMNS = (
    "app_id, deployment_id, status, reason, deployed_sha, outcome, attempts, run_after, deadline_at, lease_token, lease_until, "
    "cover_key, cover_sha256, authority, created_at, updated_at, finished_at"
)

PENDING = ("queued", "running")
REQUEUEABLE = ("superseded", "cancelled", "failed")
PRIORITY_REASON = "deployed"
CAPTURE_BUDGET = 3
FAILED_RETRY_COOLDOWN_S = 3600
WAKE_TRIGGER = "wake-redeploy"

CURRENT_DEPLOYMENT_SQL = (
    "SELECT d.id FROM data_app_deployments d WHERE d.app_id = :a AND d.mode = 'prod' AND d.state = 'succeeded' "
    "ORDER BY d.finished_at DESC NULLS LAST, d.started_at DESC LIMIT 1"
)


def _row(r: Any) -> dict[str, Any]:
    m = dict(r._mapping)
    for key in ("run_after", "deadline_at", "lease_until", "created_at", "updated_at", "finished_at"):
        m[key] = m[key].isoformat() if m.get(key) is not None else None
    m["authority"] = dict(m["authority"]) if isinstance(m.get("authority"), dict) else None
    return m


def _code_openings(app_sql: str, sha_sql: str) -> str:
    return (
        "(SELECT COALESCE(sum(o.attempts), 0) FROM data_app_screenshots o "
        f"WHERE o.app_id = {app_sql} AND o.deployed_sha = {sha_sql} AND o.status NOT IN ('done', 'deleted'))"
    )


_SPENT = f"(r.attempts >= :m OR {_code_openings('r.app_id', 'r.deployed_sha')} >= :m)"


def _closed(rows: Any) -> list[dict[str, str]]:
    return [{"app_id": str(r.app_id), "deployment_id": str(r.deployment_id), "outcome": str(r.outcome)} for r in rows]


def _lock_app(conn: Connection, app_id: str) -> None:
    conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:a, :s))"), {"a": app_id, "s": _APP_LOCK_SPACE})


class DataAppScreenshotsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def enqueue(self, app_id: str, deployment_id: str, reason: str, *, deployed_sha: str, deadline_s: int) -> bool:
        with self._engine.begin() as conn:
            return self.enqueue_in(
                conn, app_id, deployment_id, reason, deployed_sha=deployed_sha, deadline_s=deadline_s
            )[0]

    def enqueue_in(
        self, conn: Connection, app_id: str, deployment_id: str, reason: str, *, deployed_sha: str, deadline_s: int
    ) -> tuple[bool, list[dict[str, str]]]:
        _lock_app(conn, app_id)
        superseded = conn.execute(
            sa.text(
                "UPDATE data_app_screenshots SET status = 'superseded', outcome = 'superseded', lease_token = NULL, "
                "lease_until = NULL, finished_at = now(), updated_at = now() "
                "WHERE app_id = :a AND deployment_id <> :d AND status IN ('queued', 'running') "
                "RETURNING app_id, deployment_id, outcome"
            ),
            {"a": app_id, "d": deployment_id},
        ).fetchall()
        spent = conn.execute(
            sa.text(f"SELECT {_code_openings(':a', ':sha')}"), {"a": app_id, "sha": deployed_sha}
        ).scalar_one()
        if int(spent) >= CAPTURE_BUDGET:
            return False, _closed(superseded)
        inserted = conn.execute(
            sa.text(
                "INSERT INTO data_app_screenshots AS s (app_id, deployment_id, status, reason, deployed_sha, deadline_at) "
                "VALUES (:a, :d, 'queued', :r, :sha, now() + make_interval(secs => :dl)) "
                "ON CONFLICT (app_id, deployment_id) DO UPDATE SET status = 'queued', reason = EXCLUDED.reason, "
                "outcome = NULL, run_after = NULL, deadline_at = EXCLUDED.deadline_at, "
                "lease_token = NULL, lease_until = NULL, cover_key = NULL, cover_sha256 = NULL, authority = NULL, "
                "created_at = now(), updated_at = now(), finished_at = NULL "
                "WHERE (s.status IN ('superseded', 'cancelled') "
                "OR (s.status = 'failed' AND COALESCE(s.finished_at, s.updated_at) < now() - make_interval(secs => :cool))) "
                "AND s.attempts < :m "
                "RETURNING 1"
            ),
            {
                "a": app_id,
                "d": deployment_id,
                "r": reason,
                "sha": deployed_sha,
                "dl": int(deadline_s),
                "m": CAPTURE_BUDGET,
                "cool": FAILED_RETRY_COOLDOWN_S,
            },
        ).fetchone()
        return inserted is not None, _closed(superseded)

    def fail_overdue(self) -> list[dict[str, str]]:
        with self._engine.begin() as conn:
            return _closed(
                conn.execute(
                    sa.text(
                        "UPDATE data_app_screenshots SET status = 'failed', outcome = 'deadline_passed', "
                        "lease_token = NULL, lease_until = NULL, finished_at = now(), updated_at = now() "
                        "WHERE (app_id, deployment_id) IN (SELECT app_id, deployment_id FROM data_app_screenshots "
                        "WHERE deadline_at <= now() "
                        "AND (status = 'queued' OR (status = 'running' AND lease_until <= now())) "
                        "FOR UPDATE SKIP LOCKED) "
                        "RETURNING app_id, deployment_id, outcome"
                    )
                ).fetchall()
            )

    def claim(self, *, lease_s: int, max_attempts: int) -> dict[str, Any] | None:
        token = secrets.token_hex(16)
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(:k)"), {"k": BROWSER_LOCK_KEY})
            if conn.execute(sa.text(BROWSER_BUSY_SQL)).fetchone() is not None:
                return None
            row = conn.execute(
                sa.text(
                    "UPDATE data_app_screenshots SET status = 'running', lease_token = :t, "
                    "lease_until = now() + make_interval(secs => :l), run_after = NULL, updated_at = now() "
                    "WHERE (app_id, deployment_id) = ("
                    "SELECT c.app_id, c.deployment_id FROM data_app_screenshots c "
                    "WHERE ((c.status = 'queued' AND (c.run_after IS NULL OR c.run_after <= now())) "
                    "OR (c.status = 'running' AND c.lease_until <= now())) AND c.attempts < :m "
                    "AND c.deadline_at > now() "
                    f"AND {_code_openings('c.app_id', 'c.deployed_sha')} < :m "
                    "ORDER BY (c.reason = :p) DESC, c.created_at FOR UPDATE OF c SKIP LOCKED LIMIT 1) "
                    f"RETURNING {_COLUMNS}"
                ),
                {"t": token, "l": int(lease_s), "m": int(max_attempts), "p": PRIORITY_REASON},
            ).fetchone()
        return _row(row) if row is not None else None

    def has_due(self) -> bool:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT 1 FROM data_app_screenshots "
                    "WHERE ((status = 'queued' AND (run_after IS NULL OR run_after <= now())) "
                    "OR (status = 'running' AND lease_until <= now())) AND attempts < :m AND deadline_at > now() "
                    "LIMIT 1"
                ),
                {"m": CAPTURE_BUDGET},
            ).fetchone()
        return row is not None

    def get(self, app_id: str, deployment_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(f"SELECT {_COLUMNS} FROM data_app_screenshots WHERE app_id = :a AND deployment_id = :d"),
                {"a": app_id, "d": deployment_id},
            ).fetchone()
        return _row(row) if row is not None else None

    def lease_holds(self, app_id: str, deployment_id: str, token: str) -> bool:
        if not token:
            return False
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT 1 FROM data_app_screenshots WHERE app_id = :a AND deployment_id = :d "
                    "AND status = 'running' AND lease_token = :t AND lease_until > now() AND deadline_at > now()"
                ),
                {"a": app_id, "d": deployment_id, "t": token},
            ).fetchone()
        return row is not None

    def lock_lease_in(self, conn: Connection, app_id: str, deployment_id: str, token: str) -> bool:
        if not token:
            return False
        _lock_app(conn, app_id)
        if conn.execute(sa.text("SELECT 1 FROM data_apps WHERE id = :a FOR SHARE"), {"a": app_id}).fetchone() is None:
            return False
        row = conn.execute(
            sa.text(
                "SELECT 1 FROM data_app_screenshots WHERE app_id = :a AND deployment_id = :d "
                "AND status = 'running' AND lease_token = :t AND lease_until > now() AND deadline_at > now() "
                "FOR UPDATE"
            ),
            {"a": app_id, "d": deployment_id, "t": token},
        ).fetchone()
        return row is not None

    def open_attempt(self, app_id: str, deployment_id: str, token: str, *, max_attempts: int) -> bool:
        with self._engine.begin() as conn:
            return bool(
                conn.execute(
                    sa.text(
                        "UPDATE data_app_screenshots AS r SET attempts = r.attempts + 1, updated_at = now() "
                        "WHERE r.app_id = :a AND r.deployment_id = :d AND r.status = 'running' "
                        "AND r.lease_token = :t AND r.lease_until > now() AND r.deadline_at > now() "
                        f"AND NOT {_SPENT}"
                    ),
                    {"a": app_id, "d": deployment_id, "t": token, "m": int(max_attempts)},
                ).rowcount
            )

    def release(self, app_id: str, deployment_id: str, token: str, *, delay_s: int, refund: bool) -> bool:
        with self._engine.begin() as conn:
            return bool(
                conn.execute(
                    sa.text(
                        "UPDATE data_app_screenshots SET status = 'queued', "
                        "attempts = CASE WHEN :rf THEN GREATEST(attempts - 1, 0) ELSE attempts END, "
                        "lease_token = NULL, lease_until = NULL, run_after = now() + make_interval(secs => :s), "
                        "updated_at = now() "
                        "WHERE app_id = :a AND deployment_id = :d AND status = 'running' AND lease_token = :t"
                    ),
                    {"a": app_id, "d": deployment_id, "t": token, "s": int(delay_s), "rf": bool(refund)},
                ).rowcount
            )

    def retry(
        self, app_id: str, deployment_id: str, token: str, *, outcome: str, delay_s: int, max_attempts: int
    ) -> str | None:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "UPDATE data_app_screenshots AS r SET "
                    f"status = CASE WHEN {_SPENT} THEN 'failed' ELSE 'queued' END, outcome = :o, "
                    "lease_token = NULL, lease_until = NULL, "
                    f"run_after = CASE WHEN {_SPENT} THEN NULL ELSE now() + make_interval(secs => :s) END, "
                    f"finished_at = CASE WHEN {_SPENT} THEN now() ELSE NULL END, updated_at = now() "
                    "WHERE r.app_id = :a AND r.deployment_id = :d AND r.status = 'running' AND r.lease_token = :t "
                    "RETURNING status"
                ),
                {"a": app_id, "d": deployment_id, "t": token, "o": outcome, "s": int(delay_s), "m": int(max_attempts)},
            ).fetchone()
        return str(row[0]) if row is not None else None

    def close(self, app_id: str, deployment_id: str, token: str, *, status: str, outcome: str) -> bool:
        with self._engine.begin() as conn:
            return bool(
                conn.execute(
                    sa.text(
                        "UPDATE data_app_screenshots SET status = :st, outcome = :o, lease_token = NULL, "
                        "lease_until = NULL, finished_at = now(), updated_at = now() "
                        "WHERE app_id = :a AND deployment_id = :d AND status = 'running' AND lease_token = :t"
                    ),
                    {"a": app_id, "d": deployment_id, "t": token, "st": status, "o": outcome},
                ).rowcount
            )

    def complete_in(
        self,
        conn: Connection,
        app_id: str,
        deployment_id: str,
        token: str,
        *,
        cover_key: str,
        cover_sha256: str,
        authority: dict[str, Any],
    ) -> list[str]:
        done = conn.execute(
            sa.text(
                "UPDATE data_app_screenshots SET status = 'done', outcome = 'rendered', cover_key = :k, "
                "cover_sha256 = :h, authority = CAST(:au AS jsonb), lease_token = NULL, lease_until = NULL, "
                "finished_at = now(), updated_at = now() "
                "WHERE app_id = :a AND deployment_id = :d AND status = 'running' AND lease_token = :t"
            ),
            {
                "a": app_id,
                "d": deployment_id,
                "t": token,
                "k": cover_key,
                "h": cover_sha256,
                "au": json.dumps(dict(authority)),
            },
        ).rowcount
        if not done:
            return []
        return [
            str(k)
            for k in conn.execute(
                sa.text(
                    "UPDATE data_app_screenshots SET status = 'deleted', outcome = 'replaced', updated_at = now() "
                    "WHERE app_id = :a AND deployment_id <> :d AND status = 'done' AND cover_key IS NOT NULL "
                    "RETURNING cover_key"
                ),
                {"a": app_id, "d": deployment_id},
            ).scalars()
            if k
        ]

    def pictures(self, app_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not app_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT {_COLUMNS} FROM data_app_screenshots "
                    "WHERE app_id = ANY(:ids) AND status = 'done' AND cover_key IS NOT NULL "
                    "ORDER BY app_id, finished_at DESC"
                ),
                {"ids": list(app_ids)},
            ).fetchall()
        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            out.setdefault(str(r.app_id), _row(r))
        return out

    def current_deployment(self, app_id: str) -> str | None:
        with self._engine.connect() as conn:
            value = conn.execute(sa.text(CURRENT_DEPLOYMENT_SQL), {"a": app_id}).scalar()
        return str(value) if value else None

    def cancel_pending(self, outcome: str) -> list[dict[str, str]]:
        with self._engine.begin() as conn:
            return _closed(
                conn.execute(
                    sa.text(
                        "UPDATE data_app_screenshots SET status = 'cancelled', outcome = :o, lease_token = NULL, "
                        "lease_until = NULL, finished_at = now(), updated_at = now() WHERE status = 'queued' "
                        "RETURNING app_id, deployment_id, outcome"
                    ),
                    {"o": outcome},
                ).fetchall()
            )

    def fail_exhausted(self, *, max_attempts: int) -> list[dict[str, str]]:
        with self._engine.begin() as conn:
            return _closed(
                conn.execute(
                    sa.text(
                        "UPDATE data_app_screenshots SET status = 'failed', "
                        "outcome = COALESCE(outcome, 'lease_expired'), lease_token = NULL, lease_until = NULL, "
                        "finished_at = now(), updated_at = now() "
                        "WHERE status = 'running' AND lease_until <= now() AND attempts >= :m "
                        "RETURNING app_id, deployment_id, outcome"
                    ),
                    {"m": int(max_attempts)},
                ).fetchall()
            )

    def next_due_s(self) -> float | None:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text(
                    "SELECT EXTRACT(EPOCH FROM min(CASE WHEN status = 'queued' THEN COALESCE(run_after, now()) "
                    "ELSE lease_until END) - now()) FROM data_app_screenshots "
                    "WHERE status IN ('queued', 'running') AND deadline_at > now()"
                )
            ).scalar()
        return max(0.0, float(value)) if value is not None else None

    def referenced_keys(self, keys: list[str]) -> set[str]:
        if not keys:
            return set()
        with self._engine.connect() as conn:
            return {
                str(k)
                for k in conn.execute(
                    sa.text(
                        "SELECT cover_key FROM data_app_screenshots WHERE cover_key = ANY(:keys) AND status = 'done'"
                    ),
                    {"keys": list(keys)},
                ).scalars()
                if k
            }

    def lock_unreferenced_in(self, conn: Connection, app_id: str, key: str) -> bool:
        _lock_app(conn, app_id)
        row = conn.execute(
            sa.text(
                "SELECT 1 FROM data_app_screenshots WHERE app_id = :a "
                "AND ((cover_key = :k AND status = 'done') OR status = 'running') LIMIT 1"
            ),
            {"a": app_id, "k": key},
        ).fetchone()
        return row is None

    def backfill_candidates(self, *, limit: int) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT a.id AS app_id, cur.id AS deployment_id FROM data_apps a "
                        "JOIN LATERAL ("
                        "SELECT d.id FROM data_app_deployments d WHERE d.app_id = a.id AND d.mode = 'prod' "
                        "AND d.state = 'succeeded' ORDER BY d.finished_at DESC NULLS LAST, d.started_at DESC LIMIT 1"
                        ") cur ON TRUE "
                        "WHERE a.state = 'running' AND a.trashed_at IS NULL AND COALESCE(a.is_draft, FALSE) = FALSE "
                        "AND a.repo_mode <> 'linked' AND COALESCE(a.deployed_sha, '') <> '' "
                        "AND a.data_identity <> 'viewer' "
                        "AND NOT EXISTS (SELECT 1 FROM data_app_files f WHERE f.app_id = a.id "
                        "AND f.path ~ '^_cover[.](png|jpe?g|webp)$') "
                        "AND NOT EXISTS (SELECT 1 FROM data_app_screenshots s WHERE s.app_id = a.id "
                        "AND (s.status IN ('queued', 'running') "
                        "OR (s.status = 'done' AND s.authority ->> 'deployed_sha' = a.deployed_sha) "
                        "OR (s.status = 'failed' AND s.deployment_id = cur.id "
                        "AND COALESCE(s.finished_at, s.updated_at) >= now() - make_interval(secs => :cool)))) "
                        f"AND {_code_openings('a.id', 'a.deployed_sha')} < :m "
                        "ORDER BY a.last_request_at DESC NULLS LAST, a.id LIMIT :l"
                    ),
                    {"l": int(limit), "m": CAPTURE_BUDGET, "cool": FAILED_RETRY_COOLDOWN_S},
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
                        "SELECT count(*) FROM data_app_screenshots WHERE reason = 'backfill' "
                        "AND created_at > now() - make_interval(secs => :s)"
                    ),
                    {"s": int(seconds)},
                ).scalar_one()
            )
