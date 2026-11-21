from __future__ import annotations

import json
from collections.abc import Callable, Collection
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError

_JOB_COLUMNS = (
    "app_id, name, command, schedule, timeout_s, params, position, deployment_id, sha, defined_at, updated_at"
)
_RUN_COLUMNS = (
    "id, app_id, app_slug, job_name, deployment_id, created_at, started_at, finished_at, status, exit_code, summary, "
    "triggered_by, container_name, timeout_s, credential_ids, params"
)
_RUN_DETAIL_COLUMNS = f"{_RUN_COLUMNS}, log_tail"
_ONE_RUNNING = "uq_data_app_job_runs_one_running"
_COMPARED = ("command", "schedule", "timeout_s", "params")


def _in(sql: str, name: str) -> sa.TextClause:
    return sa.text(sql).bindparams(sa.bindparam(name, expanding=True))


def _violated(exc: IntegrityError) -> str | None:
    diag = getattr(getattr(exc, "orig", None), "diag", None)
    return getattr(diag, "constraint_name", None)


class DataAppJobsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def replace_jobs(
        self, app_id: str, jobs: list[dict[str, Any]], *, deployment_id: str | None, sha: str
    ) -> dict[str, list[str]]:
        added: list[str] = []
        changed: list[str] = []
        unchanged: list[str] = []
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": f"data-app-jobs:{app_id}"}
            )
            current = {
                row["name"]: dict(row)
                for row in conn.execute(
                    sa.text(f"SELECT {_JOB_COLUMNS} FROM data_app_jobs WHERE app_id = :app_id"), {"app_id": app_id}
                ).mappings()
            }
            removed = sorted(set(current) - {job["name"] for job in jobs})
            if removed:
                conn.execute(
                    _in("DELETE FROM data_app_jobs WHERE app_id = :app_id AND name IN :names", "names"),
                    {"app_id": app_id, "names": removed},
                )
            for position, job in enumerate(jobs):
                before = current.get(job["name"])
                if before is None:
                    added.append(job["name"])
                elif all(before[key] == job.get(key) for key in _COMPARED):
                    unchanged.append(job["name"])
                else:
                    changed.append(job["name"])
                conn.execute(
                    sa.text(
                        """
                        INSERT INTO data_app_jobs
                          (app_id, name, command, schedule, timeout_s, params, position, deployment_id, sha)
                        VALUES
                          (:app_id, :name, :command, :schedule, :timeout_s, CAST(:params AS JSONB), :position,
                           :deployment_id, :sha)
                        ON CONFLICT (app_id, name) DO UPDATE SET
                          command = EXCLUDED.command,
                          schedule = EXCLUDED.schedule,
                          timeout_s = EXCLUDED.timeout_s,
                          params = EXCLUDED.params,
                          position = EXCLUDED.position,
                          deployment_id = EXCLUDED.deployment_id,
                          sha = EXCLUDED.sha,
                          defined_at = CASE WHEN data_app_jobs.schedule = EXCLUDED.schedule
                                            THEN data_app_jobs.defined_at ELSE now() END,
                          updated_at = now()
                        """
                    ),
                    {
                        "app_id": app_id,
                        "name": job["name"],
                        "command": job["command"],
                        "schedule": job["schedule"],
                        "timeout_s": job["timeout_s"],
                        "params": None if job.get("params") is None else json.dumps(job["params"]),
                        "position": position,
                        "deployment_id": deployment_id,
                        "sha": sha,
                    },
                )
        return {"added": added, "changed": changed, "removed": removed, "unchanged": unchanged}

    def list_jobs(self, app_id: str) -> list[dict[str, Any]]:
        return self.list_jobs_for_apps([app_id])

    def list_jobs_for_apps(self, app_ids: list[str]) -> list[dict[str, Any]]:
        if not app_ids:
            return []
        with self._engine.connect() as conn:
            rows = conn.execute(
                _in(
                    f"SELECT {_JOB_COLUMNS} FROM data_app_jobs WHERE app_id IN :app_ids "
                    "ORDER BY app_id, position, name",
                    "app_ids",
                ),
                {"app_ids": list(app_ids)},
            ).mappings()
            return [dict(row) for row in rows]

    def list_scheduled_jobs(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT {_JOB_COLUMNS} FROM data_app_jobs WHERE schedule <> 'manual' ORDER BY app_id, position"
                )
            ).mappings()
            return [dict(row) for row in rows]

    def get_job(self, app_id: str, name: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT {_JOB_COLUMNS} FROM data_app_jobs WHERE app_id = :app_id AND name = :name"),
                    {"app_id": app_id, "name": name},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def last_runs(
        self, app_ids: list[str] | None = None, *, finished_only: bool = False
    ) -> dict[tuple[str, str], dict[str, Any]]:
        where = "WHERE status <> 'running'" if finished_only else ""
        sql = f"SELECT DISTINCT ON (app_id, job_name) {_RUN_COLUMNS} FROM data_app_job_runs {where}"
        params: dict[str, Any] = {}
        statement: sa.TextClause
        if app_ids is None:
            statement = sa.text(f"{sql} ORDER BY app_id, job_name, started_at DESC, id DESC")
        elif not app_ids:
            return {}
        else:
            joiner = "AND" if finished_only else "WHERE"
            statement = _in(
                f"{sql} {joiner} app_id IN :app_ids ORDER BY app_id, job_name, started_at DESC, id DESC", "app_ids"
            )
            params["app_ids"] = list(app_ids)
        with self._engine.connect() as conn:
            rows = conn.execute(statement, params).mappings()
            return {(row["app_id"], row["job_name"]): dict(row) for row in rows}

    def runs_ended_since_app_change(
        self, since: datetime, statuses: Collection[str], *, skip_trigger_prefix: str
    ) -> list[dict[str, str]]:
        if not statuses:
            return []
        with self._engine.connect() as conn:
            rows = conn.execute(
                _in(
                    "SELECT r.id, r.app_id FROM data_app_job_runs r JOIN data_apps a ON a.id = r.app_id "
                    "WHERE r.status IN :statuses AND r.finished_at >= :since "
                    "AND NOT starts_with(r.triggered_by, :prefix) AND a.trashed_at IS NULL "
                    "AND (a.updated_at IS NULL OR r.finished_at >= a.updated_at) ORDER BY r.app_id, r.id",
                    "statuses",
                ),
                {"statuses": list(statuses), "since": since, "prefix": skip_trigger_prefix},
            ).mappings()
            return [{"id": str(row["id"]), "app_id": str(row["app_id"])} for row in rows]

    def instance_job_run_ids(self, job_run_ids: list[str], owner_user_id: str) -> set[str]:
        from src.data_apps.jobs import INSTANCE_WORKFLOW_TRIGGER_PREFIX

        if not job_run_ids:
            return set()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT id FROM data_app_job_runs "
                    "WHERE id = ANY(CAST(:runs AS VARCHAR[])) AND starts_with(triggered_by, :prefix)"
                ),
                {"runs": job_run_ids, "prefix": f"{INSTANCE_WORKFLOW_TRIGGER_PREFIX}{owner_user_id}:"},
            )
            return {str(row[0]) for row in rows}

    def start_run(
        self,
        *,
        run_id: str,
        app_id: str,
        app_slug: str,
        job_name: str,
        deployment_id: str | None,
        triggered_by: str,
        container_name: str,
        timeout_s: int,
        keep: int,
        sha: str | None = None,
        params: dict[str, Any] | None = None,
        before_insert: Callable[[Connection], None] | None = None,
    ) -> dict[str, Any] | None:
        try:
            with self._engine.begin() as conn:
                if before_insert is not None:
                    before_insert(conn)
                row = (
                    conn.execute(
                        sa.text(
                            f"""
                            INSERT INTO data_app_job_runs
                              (id, app_id, app_slug, job_name, deployment_id, sha, triggered_by, container_name, timeout_s,
                               params)
                            VALUES
                              (:id, :app_id, :app_slug, :job_name, :deployment_id, :sha, :triggered_by, :container_name,
                               :timeout_s, CAST(:params AS JSONB))
                            RETURNING {_RUN_COLUMNS}
                            """
                        ),
                        {
                            "id": run_id,
                            "app_id": app_id,
                            "app_slug": app_slug,
                            "job_name": job_name,
                            "deployment_id": deployment_id,
                            "sha": sha,
                            "triggered_by": triggered_by,
                            "container_name": container_name,
                            "timeout_s": timeout_s,
                            "params": json.dumps(params or {}),
                        },
                    )
                    .mappings()
                    .one()
                )
                conn.execute(
                    sa.text(
                        """
                        DELETE FROM data_app_job_runs
                        WHERE app_id = :app_id AND job_name = :job_name AND status <> 'running'
                          AND NOT EXISTS (
                            SELECT 1 FROM workflow_job_links l
                            WHERE l.job_run_id = data_app_job_runs.id AND l.settled_at IS NULL
                          )
                          AND id NOT IN (
                            SELECT id FROM data_app_job_runs
                            WHERE app_id = :app_id AND job_name = :job_name
                            ORDER BY started_at DESC, id DESC
                            LIMIT :keep
                          )
                        """
                    ),
                    {"app_id": app_id, "job_name": job_name, "keep": max(keep, 1)},
                )
        except IntegrityError as exc:
            if _violated(exc) == _ONE_RUNNING:
                return None
            raise
        return dict(row)

    def set_credentials(self, run_id: str, credential_ids: list[str]) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE data_app_job_runs SET credential_ids = CAST(:ids AS JSONB) WHERE id = :id"),
                {"id": run_id, "ids": json.dumps(list(credential_ids))},
            )

    def mark_started(self, run_id: str) -> Any:
        with self._engine.begin() as conn:
            return conn.execute(
                sa.text(
                    "UPDATE data_app_job_runs SET started_at = now() WHERE id = :id AND status = 'running' "
                    "RETURNING started_at"
                ),
                {"id": run_id},
            ).scalar()

    def finish_run(
        self, run_id: str, *, status: str, exit_code: int | None, summary: str, log_tail: str
    ) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"""
                        UPDATE data_app_job_runs SET
                          status = :status,
                          exit_code = :exit_code,
                          summary = :summary,
                          log_tail = :log_tail,
                          finished_at = now()
                        WHERE id = :id AND status = 'running'
                        RETURNING {_RUN_COLUMNS}
                        """
                    ),
                    {"id": run_id, "status": status, "exit_code": exit_code, "summary": summary, "log_tail": log_tail},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def running_runs(self, app_id: str | None = None) -> list[dict[str, Any]]:
        sql = f"SELECT {_RUN_COLUMNS} FROM data_app_job_runs WHERE status = 'running'"
        params: dict[str, Any] = {}
        if app_id is not None:
            sql += " AND app_id = :app_id"
            params["app_id"] = app_id
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(f"{sql} ORDER BY started_at, id"), params).mappings()
            return [dict(row) for row in rows]

    def list_runs(self, app_id: str, job_name: str, *, limit: int, before: str | None = None) -> list[dict[str, Any]]:
        sql = f"SELECT {_RUN_COLUMNS} FROM data_app_job_runs WHERE app_id = :app_id AND job_name = :job_name"
        params: dict[str, Any] = {"app_id": app_id, "job_name": job_name, "limit": limit}
        if before is not None:
            sql += (
                " AND (started_at, id) < (SELECT started_at, id FROM data_app_job_runs"
                " WHERE id = :before AND app_id = :app_id AND job_name = :job_name)"
            )
            params["before"] = before
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(f"{sql} ORDER BY started_at DESC, id DESC LIMIT :limit"), params).mappings()
            return [dict(row) for row in rows]

    def get_run(self, app_id: str, job_name: str, run_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"SELECT {_RUN_DETAIL_COLUMNS} FROM data_app_job_runs "
                        "WHERE app_id = :app_id AND job_name = :job_name AND id = :id"
                    ),
                    {"app_id": app_id, "job_name": job_name, "id": run_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def get_run_by_id(self, run_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT id, app_id, app_slug, job_name, status, created_at FROM data_app_job_runs WHERE id = :id"
                    ),
                    {"id": run_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def run_provenance(self, run_id: str) -> dict[str, Any]:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT deployment_id, sha FROM data_app_job_runs WHERE id = :id"),
                    {"id": run_id},
                )
                .mappings()
                .first()
            )
        return {"deployment_id": row["deployment_id"], "sha": row["sha"]} if row else {}

    def delete_for_app(self, app_id: str) -> int:
        with self._engine.begin() as conn:
            runs = conn.execute(sa.text("DELETE FROM data_app_job_runs WHERE app_id = :app_id"), {"app_id": app_id})
            conn.execute(sa.text("DELETE FROM data_app_jobs WHERE app_id = :app_id"), {"app_id": app_id})
        return runs.rowcount or 0
