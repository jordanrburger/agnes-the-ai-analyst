from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_LOCK_KEY = 73162040

_COLUMNS = (
    "id, caller_key, user_id, principal, target_kind, target_url, artifact_id, version_number, version_sha256, "
    "config, status, outcome, error, report, created_at, started_at, deadline_at, finished_at, expires_at"
)

ACTIVE = ("queued", "running")


def _row(r: Any) -> dict[str, Any]:
    m = dict(r._mapping)
    for key in ("principal", "config", "report"):
        if isinstance(m.get(key), str):
            m[key] = json.loads(m[key])
    for key in ("created_at", "started_at", "deadline_at", "finished_at", "expires_at"):
        m[key] = m[key].isoformat() if m.get(key) is not None else None
    return m


class RenderJobsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def enqueue(self, job: dict[str, Any], *, max_queued: int, max_active_per_caller: int) -> dict[str, Any] | str:
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(:k)"), {"k": _LOCK_KEY})
            queued = conn.execute(sa.text("SELECT count(*) FROM render_jobs WHERE status = 'queued'")).scalar_one()
            if int(queued) >= max_queued:
                return "queue_full"
            active = conn.execute(
                sa.text("SELECT count(*) FROM render_jobs WHERE caller_key = :c AND status IN ('queued', 'running')"),
                {"c": job["caller_key"]},
            ).scalar_one()
            if int(active) >= max_active_per_caller:
                return "caller_busy"
            row = conn.execute(
                sa.text(
                    "INSERT INTO render_jobs (id, caller_key, user_id, principal, target_kind, target_url, artifact_id, "
                    "version_number, version_sha256, config, status, expires_at) VALUES (:id, :caller_key, :user_id, "
                    "CAST(:principal AS jsonb), :target_kind, :target_url, :artifact_id, :version_number, "
                    ":version_sha256, CAST(:config AS jsonb), 'queued', "
                    "now() + make_interval(secs => :retention_s)) "
                    f"RETURNING {_COLUMNS}"
                ),
                {
                    "id": job["id"],
                    "caller_key": job["caller_key"],
                    "user_id": job["user_id"],
                    "principal": json.dumps(job.get("principal")) if job.get("principal") is not None else None,
                    "target_kind": job["target_kind"],
                    "target_url": job.get("target_url"),
                    "artifact_id": job.get("artifact_id"),
                    "version_number": job.get("version_number"),
                    "version_sha256": job.get("version_sha256"),
                    "config": json.dumps(job.get("config") or {}),
                    "retention_s": int(job["retention_s"]),
                },
            ).one()
        return _row(row)

    def claim_next(self, *, max_running: int, timeout_s: int) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(:k)"), {"k": _LOCK_KEY})
            running = conn.execute(sa.text("SELECT count(*) FROM render_jobs WHERE status = 'running'")).scalar_one()
            if int(running) >= max_running:
                return None
            row = conn.execute(
                sa.text(
                    "UPDATE render_jobs SET status = 'running', started_at = now(), "
                    "deadline_at = now() + make_interval(secs => :t) "
                    "WHERE id = (SELECT id FROM render_jobs WHERE status = 'queued' ORDER BY created_at "
                    "FOR UPDATE SKIP LOCKED LIMIT 1) "
                    f"RETURNING {_COLUMNS}"
                ),
                {"t": int(timeout_s)},
            ).fetchone()
        return _row(row) if row is not None else None

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.text(f"SELECT {_COLUMNS} FROM render_jobs WHERE id = :id"), {"id": job_id}).fetchone()
        return _row(row) if row is not None else None

    def running_for(self, job_id: str, user_id: str) -> bool:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT 1 FROM render_jobs WHERE id = :id AND user_id = :u AND status = 'running' "
                    "AND deadline_at > now()"
                ),
                {"id": job_id, "u": user_id},
            ).fetchone()
        return row is not None

    def finish(
        self,
        job_id: str,
        *,
        status: str,
        outcome: str | None,
        error: str | None,
        report: list[dict[str, Any]],
        evidence: list[dict[str, Any]],
    ) -> bool:
        with self._engine.begin() as conn:
            updated = conn.execute(
                sa.text(
                    "UPDATE render_jobs SET status = :s, outcome = :o, error = :e, report = CAST(:r AS jsonb), "
                    "finished_at = now() WHERE id = :id AND status = 'running'"
                ),
                {"id": job_id, "s": status, "o": outcome, "e": error, "r": json.dumps(report)},
            ).rowcount
            if not updated:
                return False
            for item in evidence:
                conn.execute(
                    sa.text(
                        "INSERT INTO render_evidence (job_id, idx, viewport, width, height, sha256, png) "
                        "VALUES (:job, :idx, :viewport, :width, :height, :sha256, :png)"
                    ),
                    {"job": job_id, **item},
                )
        return True

    def requeue(self, job_id: str) -> bool:
        with self._engine.begin() as conn:
            return bool(
                conn.execute(
                    sa.text(
                        "UPDATE render_jobs SET status = 'queued', started_at = NULL, deadline_at = NULL "
                        "WHERE id = :id AND status = 'running'"
                    ),
                    {"id": job_id},
                ).rowcount
            )

    def cancel_queued(self, error: str) -> int:
        with self._engine.begin() as conn:
            return int(
                conn.execute(
                    sa.text(
                        "UPDATE render_jobs SET status = 'cancelled', error = :e, finished_at = now() "
                        "WHERE status = 'queued'"
                    ),
                    {"e": error},
                ).rowcount
                or 0
            )

    def cancel_one_queued(self, job_id: str, error: str) -> bool:
        with self._engine.begin() as conn:
            return bool(
                conn.execute(
                    sa.text(
                        "UPDATE render_jobs SET status = 'cancelled', error = :e, finished_at = now() "
                        "WHERE id = :id AND status = 'queued'"
                    ),
                    {"id": job_id, "e": error},
                ).rowcount
            )

    def fail_overdue(self, *, grace_s: int, queue_limit_s: int) -> int:
        with self._engine.begin() as conn:
            running = conn.execute(
                sa.text(
                    "UPDATE render_jobs SET status = 'failed', error = 'interrupted', finished_at = now() "
                    "WHERE status = 'running' AND deadline_at < now() - make_interval(secs => :g)"
                ),
                {"g": int(grace_s)},
            ).rowcount
            queued = conn.execute(
                sa.text(
                    "UPDATE render_jobs SET status = 'failed', error = 'queue_timeout', finished_at = now() "
                    "WHERE status = 'queued' AND created_at < now() - make_interval(secs => :q)"
                ),
                {"q": int(queue_limit_s)},
            ).rowcount
        return int(running or 0) + int(queued or 0)

    def purge_expired(self, limit: int = 500) -> int:
        with self._engine.begin() as conn:
            return int(
                conn.execute(
                    sa.text(
                        "DELETE FROM render_jobs WHERE id IN (SELECT id FROM render_jobs WHERE expires_at < now() "
                        "AND status NOT IN ('queued', 'running') LIMIT :n)"
                    ),
                    {"n": int(limit)},
                ).rowcount
                or 0
            )

    def evidence_index(self, job_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT idx, viewport, width, height, sha256, octet_length(png) AS bytes FROM render_evidence "
                    "WHERE job_id = :id ORDER BY idx"
                ),
                {"id": job_id},
            ).fetchall()
        return [dict(r._mapping) for r in rows]

    def evidence_png(self, job_id: str, idx: int) -> bytes | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT png FROM render_evidence WHERE job_id = :id AND idx = :idx"),
                {"id": job_id, "idx": int(idx)},
            ).fetchone()
        return bytes(row[0]) if row is not None else None
