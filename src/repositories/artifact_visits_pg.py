"""Artifact visits: measured document loads. POSTGRES-ONLY (A3).

PG-ONLY (A3 PG-first ratchet): no DuckDB sibling; registered ``PG``-only in
:data:`src.repositories._REGISTRY`. Schema: migration ``0487_artifact_visits``,
model ``src.models.artifacts.ArtifactVisit``. Rules: ``docs/artifacts.md`` ->
*Access analytics*.

Every state change here is one statement, so a report, a close and a pending
webhook need no lock ordering between them: a report matches only a row with
``closed_at IS NULL``, and Postgres re-evaluates that predicate after waiting
on a close.
"""

from __future__ import annotations

from typing import Any

import json

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_COLUMNS = """
    CAST(v.id AS TEXT) AS id, v.artifact_id, v.page_id, v.version_number,
    v.utm_source, v.utm_medium, v.utm_campaign, v.utm_term, v.utm_content,
    v.seq, v.interacted, v.active_seconds, v.scroll_max_pct, v.scroll_mode,
    v.started_at, v.last_report_at, v.closed_at, v.user_id
"""

ACTIVE_SLACK_SECONDS = 2


class ArtifactVisitsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def report(
        self,
        *,
        visit_id: str,
        artifact_id: str,
        page_id: str | None,
        version_number: int | None,
        utm: dict[str, str],
        started_epoch: int,
        seq: int,
        active_seconds: int,
        scroll_pct: int | None,
        scroll_mode: str,
        interacted: bool,
        max_new_per_hour: int,
        insert: bool = True,
    ) -> bool:
        values = {
            "id": visit_id,
            "pid": artifact_id,
            "seq": seq,
            "active": active_seconds,
            "scroll": scroll_pct,
            "mode": scroll_mode,
            "interacted": interacted,
            "slack": ACTIVE_SLACK_SECONDS,
        }
        with self._engine.begin() as conn:
            updated = conn.execute(
                sa.text(
                    """
                    UPDATE artifact_visits SET
                      seq = CAST(:seq AS INTEGER),
                      active_seconds = GREATEST(
                        active_seconds,
                        LEAST(
                          CAST(:active AS INTEGER),
                          CAST(extract(epoch FROM now() - started_at) AS INTEGER) + CAST(:slack AS INTEGER)
                        )
                      ),
                      scroll_max_pct = CASE
                        WHEN CAST(:scroll AS SMALLINT) IS NULL THEN scroll_max_pct
                        ELSE GREATEST(COALESCE(scroll_max_pct, 0), CAST(:scroll AS SMALLINT))
                      END,
                      scroll_mode = CASE
                        WHEN CAST(:mode AS TEXT) = 'none' THEN scroll_mode ELSE CAST(:mode AS TEXT)
                      END,
                      interacted = interacted OR CAST(:interacted AS BOOLEAN),
                      last_report_at = now()
                    WHERE id = CAST(:id AS UUID)
                      AND artifact_id = CAST(:pid AS TEXT)
                      AND closed_at IS NULL
                      AND seq < CAST(:seq AS INTEGER)
                    """
                ),
                values,
            ).rowcount
            if updated or not insert:
                return bool(updated)
            exists = conn.execute(
                sa.text("SELECT 1 FROM artifact_visits WHERE id = CAST(:id AS UUID)"), {"id": visit_id}
            ).first()
            if exists:
                return False
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtext('artifact-visits:' || CAST(:pid AS TEXT)))"),
                {"pid": artifact_id},
            )
            inserted = conn.execute(
                sa.text(
                    """
                    INSERT INTO artifact_visits
                      (id, artifact_id, page_id, version_number,
                       utm_source, utm_medium, utm_campaign, utm_term, utm_content,
                       seq, interacted, active_seconds, scroll_max_pct, scroll_mode, started_at)
                    SELECT CAST(:id AS UUID), CAST(:pid AS TEXT), CAST(:page AS TEXT), CAST(:ver AS INTEGER),
                           CAST(:utm_source AS TEXT), CAST(:utm_medium AS TEXT), CAST(:utm_campaign AS TEXT),
                           CAST(:utm_term AS TEXT), CAST(:utm_content AS TEXT),
                           CAST(:seq AS INTEGER), CAST(:interacted AS BOOLEAN),
                           LEAST(
                             CAST(:active AS INTEGER),
                             GREATEST(
                               CAST(extract(epoch FROM now()) AS BIGINT) - CAST(:started AS BIGINT), 0
                             ) + CAST(:slack AS INTEGER)
                           ),
                           CAST(:scroll AS SMALLINT), CAST(:mode AS TEXT),
                           to_timestamp(CAST(:started AS BIGINT))
                     WHERE (
                        SELECT count(*) FROM artifact_visits
                         WHERE artifact_id = CAST(:pid AS TEXT)
                           AND admitted_at > now() - interval '1 hour'
                           AND user_id IS NULL
                     ) < CAST(:cap AS INTEGER)
                    ON CONFLICT (id) DO NOTHING
                    """
                ),
                {
                    **values,
                    "page": page_id,
                    "ver": version_number,
                    "cap": max_new_per_hour,
                    "started": started_epoch,
                    "utm_source": utm.get("utm_source"),
                    "utm_medium": utm.get("utm_medium"),
                    "utm_campaign": utm.get("utm_campaign"),
                    "utm_term": utm.get("utm_term"),
                    "utm_content": utm.get("utm_content"),
                },
            ).rowcount
        return bool(inserted)

    def admit_named(
        self,
        *,
        visit_id: str,
        artifact_id: str,
        user_id: str,
        reader_binding: dict[str, Any],
        page_id: str | None,
        version_number: int | None,
        utm: dict[str, str],
    ) -> bool:
        with self._engine.begin() as conn:
            inserted = conn.execute(
                sa.text(
                    """
                    INSERT INTO artifact_visits
                      (id, artifact_id, page_id, version_number,
                       utm_source, utm_medium, utm_campaign, utm_term, utm_content,
                       seq, user_id, reader_binding)
                    VALUES (CAST(:id AS UUID), CAST(:pid AS TEXT), CAST(:page AS TEXT), CAST(:ver AS INTEGER),
                            CAST(:utm_source AS TEXT), CAST(:utm_medium AS TEXT), CAST(:utm_campaign AS TEXT),
                            CAST(:utm_term AS TEXT), CAST(:utm_content AS TEXT),
                            0, CAST(:uid AS TEXT), CAST(:binding AS JSONB))
                    ON CONFLICT (id) DO NOTHING
                    """
                ),
                {
                    "id": visit_id,
                    "pid": artifact_id,
                    "page": page_id,
                    "ver": version_number,
                    "uid": user_id,
                    "binding": json.dumps(reader_binding),
                    "utm_source": utm.get("utm_source"),
                    "utm_medium": utm.get("utm_medium"),
                    "utm_campaign": utm.get("utm_campaign"),
                    "utm_term": utm.get("utm_term"),
                    "utm_content": utm.get("utm_content"),
                },
            ).rowcount
        return bool(inserted)

    def open_named(self, visit_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT CAST(id AS TEXT) AS id, artifact_id, user_id, reader_binding "
                        "FROM artifact_visits "
                        "WHERE id = CAST(:id AS UUID) AND closed_at IS NULL "
                        "AND user_id IS NOT NULL AND reader_binding IS NOT NULL"
                    ),
                    {"id": visit_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def close_idle(self, *, close_minutes: int, min_active_seconds: int, batch: int = 500) -> int:
        with self._engine.begin() as conn:
            return conn.execute(
                sa.text(
                    """
                    WITH due AS (
                      SELECT id FROM artifact_visits
                       WHERE closed_at IS NULL
                         AND last_report_at < now() - make_interval(mins => CAST(:minutes AS INTEGER))
                       ORDER BY last_report_at
                       LIMIT :batch
                       FOR UPDATE SKIP LOCKED
                    )
                    UPDATE artifact_visits v
                       SET closed_at = now(),
                           reader_binding = NULL,
                           webhook_pending = v.interacted AND v.active_seconds >= CAST(:min_active AS INTEGER)
                      FROM due
                     WHERE v.id = due.id
                    """
                ),
                {"minutes": close_minutes, "batch": batch, "min_active": min_active_seconds},
            ).rowcount

    def get(self, visit_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT {_COLUMNS} FROM artifact_visits v WHERE v.id = CAST(:id AS UUID)"),
                    {"id": visit_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def pending_webhooks(self, *, limit: int = 200) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM artifact_visits v WHERE v.webhook_pending "
                        "ORDER BY v.closed_at LIMIT :lim"
                    ),
                    {"lim": max(1, int(limit))},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def clear_webhook_pending(self, visit_id: str) -> bool:
        with self._engine.begin() as conn:
            cleared = conn.execute(
                sa.text(
                    "UPDATE artifact_visits SET webhook_pending = false "
                    "WHERE id = CAST(:id AS UUID) AND webhook_pending"
                ),
                {"id": visit_id},
            ).rowcount
        return bool(cleared)

    def list(
        self, artifact_id: str, *, include_uninteracted: bool = False, limit: int = 50, offset: int = 0
    ) -> dict[str, Any]:
        params = {
            "pid": artifact_id,
            "every": bool(include_uninteracted),
            "lim": max(1, int(limit)),
            "off": max(0, int(offset)),
        }
        with self._engine.connect() as conn:
            total = conn.execute(
                sa.text(
                    "SELECT count(*) FROM artifact_visits v "
                    "WHERE v.artifact_id = :pid AND (CAST(:every AS BOOLEAN) OR v.interacted)"
                ),
                params,
            ).scalar_one()
            rows = (
                conn.execute(
                    sa.text(
                        f"""
                        SELECT {_COLUMNS}, p.title AS page_title
                          FROM artifact_visits v
                          LEFT JOIN artifact_pages p ON p.artifact_id = v.artifact_id AND p.id = v.page_id
                         WHERE v.artifact_id = :pid AND (CAST(:every AS BOOLEAN) OR v.interacted)
                         ORDER BY v.started_at DESC, v.id DESC
                         LIMIT :lim OFFSET :off
                        """
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        return {"total": int(total), "rows": [dict(r) for r in rows]}

    def prune_older_than(self, days: int, *, batch: int = 5000) -> int:
        removed = 0
        while True:
            with self._engine.begin() as conn:
                count = conn.execute(
                    sa.text(
                        """
                        DELETE FROM artifact_visits
                         WHERE id IN (
                           SELECT id FROM artifact_visits
                            WHERE COALESCE(closed_at, last_report_at)
                                  < now() - make_interval(days => CAST(:days AS INTEGER))
                            LIMIT :batch
                         )
                        """
                    ),
                    {"days": days, "batch": batch},
                ).rowcount
            removed += count
            if count < batch:
                return removed
