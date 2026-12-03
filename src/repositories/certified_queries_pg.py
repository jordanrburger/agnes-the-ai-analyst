from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError

RECERTIFIED_JOB_KIND = "certified-query-recertified"

_QUERY_COLUMNS = (
    "id, slug, title, question, sql, parameters, inputs, metric_id, definition, definition_hash, canon_version, "
    "refresh_on_open, owner_user_id, created_by, created_at, updated_at, deleted_at"
)
_CERT_COLUMNS = (
    "id, certified_query_id, definition_hash, reference_owner_user_id, reference_params, expected_result, "
    "tolerance, input_fingerprints, certified_by, certified_at, admin_override, revoked_at, revoked_by, "
    "revoke_reason"
)
_UPDATABLE = frozenset(
    {"title", "question", "sql", "parameters", "inputs", "metric_id", "definition", "definition_hash", "canon_version"}
)
_JSON_FIELDS = frozenset({"parameters", "inputs", "definition"})


class SlugTaken(Exception):
    pass


class DefinitionChanged(Exception):
    pass


class CertifiedQueriesPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def create(
        self,
        *,
        slug: str,
        title: str,
        question: str,
        sql: str,
        parameters: list[dict[str, Any]],
        inputs: list[dict[str, Any]],
        metric_id: str | None,
        definition: dict[str, Any],
        definition_hash: str,
        canon_version: int,
        created_by: str,
    ) -> dict[str, Any]:
        query_id = uuid4().hex
        try:
            with self._engine.begin() as conn:
                conn.execute(
                    sa.text(
                        """
                        INSERT INTO certified_queries
                          (id, slug, title, question, sql, parameters, inputs, metric_id, definition, definition_hash,
                           canon_version, created_by, created_at, updated_at)
                        VALUES
                          (:id, :slug, :title, :question, :sql, CAST(:parameters AS JSONB), CAST(:inputs AS JSONB),
                           :metric_id,
                           CAST(:definition AS JSONB), :definition_hash, :canon_version, :created_by,
                           CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                        """
                    ),
                    {
                        "id": query_id,
                        "slug": slug,
                        "title": title,
                        "question": question,
                        "sql": sql,
                        "parameters": json.dumps(parameters),
                        "inputs": json.dumps(inputs),
                        "metric_id": metric_id,
                        "definition": json.dumps(definition),
                        "definition_hash": definition_hash,
                        "canon_version": canon_version,
                        "created_by": created_by,
                    },
                )
        except IntegrityError as exc:
            if "uq_certified_queries_slug_live" in str(exc):
                raise SlugTaken(slug) from None
            raise
        return self.get(query_id)  # type: ignore[return-value]

    def get(self, query_id: str) -> dict[str, Any] | None:
        return self._fetch("id = :ref", query_id)

    def get_by_slug(self, slug: str) -> dict[str, Any] | None:
        return self._fetch("slug = :ref", slug)

    def get_many(self, query_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not query_ids:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_QUERY_COLUMNS} FROM certified_queries WHERE id = ANY(:ids) AND deleted_at IS NULL"
                    ),
                    {"ids": list(query_ids)},
                )
                .mappings()
                .all()
            )
        return {str(r["id"]): dict(r) for r in rows}

    def _fetch(self, where: str, ref: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT {_QUERY_COLUMNS} FROM certified_queries WHERE {where} AND deleted_at IS NULL"),
                    {"ref": ref},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def list_active(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_QUERY_COLUMNS} FROM certified_queries WHERE deleted_at IS NULL ORDER BY title, id"
                    )
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def update(self, query_id: str, **fields: Any) -> dict[str, Any] | None:
        assignments: list[str] = []
        params: dict[str, Any] = {"id": query_id}
        for name, value in fields.items():
            if name not in _UPDATABLE:
                raise ValueError(f"cannot update {name}")
            if name in _JSON_FIELDS:
                assignments.append(f"{name} = CAST(:{name} AS JSONB)")
                params[name] = json.dumps(value)
            else:
                assignments.append(f"{name} = :{name}")
                params[name] = value
        if not assignments:
            return self.get(query_id)
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    f"UPDATE certified_queries SET {', '.join(assignments)}, updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = :id AND deleted_at IS NULL"
                ),
                params,
            )
        return self.get(query_id) if result.rowcount else None

    def set_refresh_on_open(self, query_id: str, refresh_on_open: bool) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE certified_queries SET refresh_on_open = :flag, updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = :id AND deleted_at IS NULL"
                ),
                {"id": query_id, "flag": refresh_on_open},
            )
        return self.get(query_id) if result.rowcount else None

    def set_owner(self, query_id: str, owner_user_id: str | None) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE certified_queries SET owner_user_id = :owner, updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = :id AND deleted_at IS NULL"
                ),
                {"id": query_id, "owner": owner_user_id},
            )
        return self.get(query_id) if result.rowcount else None

    def soft_delete(self, query_id: str, revoked_by: str) -> list[str] | None:
        with self._engine.begin() as conn:
            deleted = conn.execute(
                sa.text(
                    "UPDATE certified_queries SET deleted_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = :id AND deleted_at IS NULL"
                ),
                {"id": query_id},
            )
            if not deleted.rowcount:
                return None
            rows = conn.execute(
                sa.text(
                    """
                    UPDATE certified_query_certifications
                    SET revoked_at = CURRENT_TIMESTAMP, revoked_by = :by, revoke_reason = 'query deleted'
                    WHERE certified_query_id = :id AND revoked_at IS NULL
                    RETURNING id
                    """
                ),
                {"id": query_id, "by": revoked_by},
            ).all()
        return [r[0] for r in rows]

    def certify(
        self,
        *,
        query_id: str,
        expected_definition_hash: str,
        owner_user_id: str,
        reference_params: dict[str, Any],
        expected_result: dict[str, Any],
        tolerance: dict[str, Any],
        certified_by: str,
        admin_override: bool,
        input_fingerprints: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        from src.repositories.jobs_pg import insert_job_row, notify_job_waiters
        from src.semantic.certified_query import part_hashes

        certification_id = uuid4().hex
        with self._engine.begin() as conn:
            current = (
                conn.execute(
                    sa.text(
                        "SELECT definition_hash, owner_user_id, definition FROM certified_queries "
                        "WHERE id = :id AND deleted_at IS NULL FOR UPDATE"
                    ),
                    {"id": query_id},
                )
                .mappings()
                .first()
            )
            if (
                current is None
                or current["definition_hash"] != expected_definition_hash
                or current["owner_user_id"] != owner_user_id
            ):
                raise DefinitionChanged(query_id)
            recertified = conn.execute(
                sa.text("SELECT EXISTS (SELECT 1 FROM certified_query_certifications WHERE certified_query_id = :id)"),
                {"id": query_id},
            ).scalar_one()
            conn.execute(
                sa.text(
                    """
                    INSERT INTO certified_query_certifications
                      (id, certified_query_id, definition_hash, reference_owner_user_id, reference_params,
                       expected_result, tolerance, input_fingerprints, certified_by, certified_at, admin_override,
                       part_hashes)
                    VALUES
                      (:id, :query_id, :definition_hash, :owner, CAST(:reference_params AS JSONB),
                       CAST(:expected_result AS JSONB), CAST(:tolerance AS JSONB),
                       CAST(:input_fingerprints AS JSONB), :certified_by, clock_timestamp(), :admin_override,
                       CAST(:part_hashes AS JSONB))
                    """
                ),
                {
                    "id": certification_id,
                    "query_id": query_id,
                    "definition_hash": expected_definition_hash,
                    "owner": owner_user_id,
                    "reference_params": json.dumps(reference_params),
                    "expected_result": json.dumps(expected_result),
                    "tolerance": json.dumps(tolerance),
                    "input_fingerprints": json.dumps(input_fingerprints) if input_fingerprints is not None else None,
                    "certified_by": certified_by,
                    "admin_override": admin_override,
                    "part_hashes": json.dumps(part_hashes(current["definition"])),
                },
            )
            if recertified:
                conn.execute(
                    sa.text(
                        """
                        INSERT INTO certified_query_recertification_notices (certification_id, artifact_id)
                        SELECT DISTINCT CAST(:certification_id AS TEXT), u.artifact_id
                        FROM artifact_certified_query_usage u
                        JOIN artifacts a ON a.id = u.artifact_id
                        WHERE u.certified_query_id = :query_id AND a.status <> 'trashed' AND a.import_state IS NULL
                        """
                    ),
                    {"certification_id": certification_id, "query_id": query_id},
                )
                insert_job_row(
                    conn,
                    kind=RECERTIFIED_JOB_KIND,
                    payload={"certification_id": certification_id},
                    priority=0,
                    run_after=None,
                    max_attempts=5,
                    idempotency_key=f"{RECERTIFIED_JOB_KIND}:{certification_id}",
                    created_at=datetime.now(UTC),
                )
        if recertified:
            notify_job_waiters(self._engine)
        return self.get_certification(certification_id)  # type: ignore[return-value]

    def unsent_recertifications(self, query_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """
                        SELECT c.id, c.certified_query_id, c.definition_hash, c.reference_owner_user_id,
                               c.certified_by, c.certified_at, c.part_hashes, q.slug,
                               p.definition_hash AS previous_definition_hash,
                               p.reference_owner_user_id AS previous_owner_user_id,
                               p.part_hashes AS previous_part_hashes
                        FROM certified_query_certifications c
                        JOIN certified_queries q ON q.id = c.certified_query_id
                        LEFT JOIN LATERAL (
                          SELECT e.definition_hash, e.reference_owner_user_id, e.part_hashes
                          FROM certified_query_certifications e
                          WHERE e.certified_query_id = c.certified_query_id
                            AND (e.certified_at, e.id) < (c.certified_at, c.id)
                          ORDER BY e.certified_at DESC, e.id DESC LIMIT 1
                        ) p ON TRUE
                        WHERE c.certified_query_id = :query_id AND EXISTS (
                          SELECT 1 FROM certified_query_recertification_notices n
                          WHERE n.certification_id = c.id AND n.notified_at IS NULL
                        )
                        ORDER BY c.certified_at, c.id
                        """
                    ),
                    {"query_id": query_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def settle_unreachable_notices(self, certification_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    UPDATE certified_query_recertification_notices n SET notified_at = CURRENT_TIMESTAMP
                    WHERE n.certification_id = :id AND n.notified_at IS NULL AND NOT EXISTS (
                      SELECT 1 FROM artifacts a
                      WHERE a.id = n.artifact_id AND a.status <> 'trashed' AND a.import_state IS NULL
                    )
                    """
                ),
                {"id": certification_id},
            )

    def unsent_notice_owners(self, certification_id: str, after: str, limit: int) -> list[str]:
        with self._engine.connect() as conn:
            return list(
                conn.execute(
                    sa.text(
                        """
                        SELECT DISTINCT a.owner_user_id
                        FROM certified_query_recertification_notices n
                        JOIN artifacts a ON a.id = n.artifact_id
                        WHERE n.certification_id = :id AND n.notified_at IS NULL AND a.owner_user_id > :after
                          AND a.status <> 'trashed' AND a.import_state IS NULL
                        ORDER BY a.owner_user_id LIMIT :limit
                        """
                    ),
                    {"id": certification_id, "after": after, "limit": limit},
                ).scalars()
            )

    def take_owner_notices(self, conn: Connection, certification_id: str, owner_user_id: str) -> list[dict[str, Any]]:
        conn.execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"{RECERTIFIED_JOB_KIND}:{certification_id}:{owner_user_id}"},
        )
        rows = (
            conn.execute(
                sa.text(
                    """
                    SELECT a.id, a.title, a.share_id, COALESCE((
                      SELECT bool_and(l.artifact_id IS NOT NULL)
                      FROM certified_query_certifications c
                      JOIN artifact_certified_query_usage u
                        ON u.certified_query_id = c.certified_query_id AND u.artifact_id = n.artifact_id
                      LEFT JOIN artifact_certified_locks l
                        ON l.artifact_id = u.artifact_id AND l.query_name = u.query_name
                       AND l.certified_query_id = u.certified_query_id
                      WHERE c.id = n.certification_id
                    ), FALSE) AS locked
                    FROM certified_query_recertification_notices n
                    JOIN artifacts a ON a.id = n.artifact_id
                    WHERE n.certification_id = :id AND n.notified_at IS NULL AND a.owner_user_id = :owner
                      AND a.status <> 'trashed' AND a.import_state IS NULL
                    ORDER BY a.title, a.id
                    FOR UPDATE OF n SKIP LOCKED
                    """
                ),
                {"id": certification_id, "owner": owner_user_id},
            )
            .mappings()
            .all()
        )
        return [dict(r) for r in rows]

    def mark_notified(self, conn: Connection, certification_id: str, artifact_ids: list[str]) -> None:
        conn.execute(
            sa.text(
                "UPDATE certified_query_recertification_notices SET notified_at = CURRENT_TIMESTAMP "
                "WHERE certification_id = :id AND artifact_id = ANY(:artifact_ids)"
            ),
            {"id": certification_id, "artifact_ids": artifact_ids},
        )

    def get_certification(self, certification_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return self.get_certification_in(conn, certification_id)

    @staticmethod
    def get_certification_in(conn: Connection, certification_id: str) -> dict[str, Any] | None:
        row = (
            conn.execute(
                sa.text(f"SELECT {_CERT_COLUMNS} FROM certified_query_certifications WHERE id = :id"),
                {"id": certification_id},
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def certifications(self, certification_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not certification_ids:
            return {}
        with self._engine.connect() as conn:
            return self.certifications_in(conn, certification_ids)

    def certifications_in(self, conn: Connection, certification_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not certification_ids:
            return {}
        rows = (
            conn.execute(
                sa.text(f"SELECT {_CERT_COLUMNS} FROM certified_query_certifications WHERE id = ANY(:ids)"),
                {"ids": certification_ids},
            )
            .mappings()
            .all()
        )
        return {r["id"]: dict(r) for r in rows}

    def newest_active_certifications(self, query_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not query_ids:
            return {}
        with self._engine.connect() as conn:
            return self._newest_active_in(conn, query_ids)

    @staticmethod
    def _newest_active_in(conn: Connection, query_ids: list[str]) -> dict[str, dict[str, Any]]:
        rows = (
            conn.execute(
                sa.text(
                    f"""
                    SELECT DISTINCT ON (certified_query_id) {_CERT_COLUMNS}
                    FROM certified_query_certifications
                    WHERE certified_query_id = ANY(:ids) AND revoked_at IS NULL
                    ORDER BY certified_query_id, certified_at DESC, id DESC
                    """
                ),
                {"ids": query_ids},
            )
            .mappings()
            .all()
        )
        return {r["certified_query_id"]: dict(r) for r in rows}

    def lock_current_in(
        self, conn: Connection, query_ids: list[str]
    ) -> dict[str, tuple[dict[str, Any], dict[str, Any] | None]]:
        ids = sorted(set(query_ids))
        if not ids:
            return {}
        rows = (
            conn.execute(
                sa.text(
                    f"SELECT {_QUERY_COLUMNS} FROM certified_queries "
                    "WHERE id = ANY(:ids) AND deleted_at IS NULL ORDER BY id FOR SHARE"
                ),
                {"ids": ids},
            )
            .mappings()
            .all()
        )
        certifications = self._newest_active_in(conn, ids)
        return {r["id"]: (dict(r), certifications.get(r["id"])) for r in rows}

    def revoke_active(self, query_id: str, revoked_by: str, reason: str) -> list[str]:
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT 1 FROM certified_queries WHERE id = :id FOR UPDATE"), {"id": query_id})
            rows = conn.execute(
                sa.text(
                    """
                    UPDATE certified_query_certifications
                    SET revoked_at = CURRENT_TIMESTAMP, revoked_by = :by, revoke_reason = :reason
                    WHERE certified_query_id = :id AND revoked_at IS NULL
                    RETURNING id
                    """
                ),
                {"id": query_id, "by": revoked_by, "reason": reason},
            ).all()
        return [r[0] for r in rows]

    def get_check(self, certification_id: str) -> dict[str, Any] | None:
        return self.checks_for([certification_id]).get(certification_id)

    def checks_for(self, certification_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not certification_ids:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT certification_id, last_check_at, status, detail FROM certified_query_checks "
                        "WHERE certification_id = ANY(:ids)"
                    ),
                    {"ids": certification_ids},
                )
                .mappings()
                .all()
            )
        return {r["certification_id"]: dict(r) for r in rows}

    def in_use_query_ids(self) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT DISTINCT u.certified_query_id FROM artifact_certified_query_usage u "
                    "JOIN certified_queries q ON q.id = u.certified_query_id AND q.deleted_at IS NULL "
                    "ORDER BY u.certified_query_id"
                )
            ).all()
        return [r[0] for r in rows]

    def swept_query_ids(self) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT u.certified_query_id FROM artifact_certified_query_usage u "
                    "JOIN certified_queries q ON q.id = u.certified_query_id AND q.deleted_at IS NULL "
                    "UNION SELECT q.id FROM certified_queries q "
                    "WHERE q.deleted_at IS NULL AND jsonb_array_length(q.inputs) > 0 "
                    "ORDER BY 1"
                )
            ).all()
        return [r[0] for r in rows]

    def record_check(
        self, certification_id: str, started_at: datetime, status: str, detail: dict[str, Any] | None
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            current = conn.execute(
                sa.text(
                    """
                    SELECT c.certified_query_id
                    FROM certified_query_certifications c
                    JOIN certified_queries q ON q.id = c.certified_query_id AND q.deleted_at IS NULL
                    WHERE c.id = :id
                      AND c.revoked_at IS NULL
                      AND c.definition_hash = q.definition_hash
                      AND c.reference_owner_user_id = q.owner_user_id
                      AND NOT EXISTS (
                        SELECT 1 FROM certified_query_certifications newer
                        WHERE newer.certified_query_id = c.certified_query_id
                          AND newer.revoked_at IS NULL
                          AND (newer.certified_at, newer.id) > (c.certified_at, c.id)
                      )
                    FOR UPDATE OF c
                    """
                ),
                {"id": certification_id},
            ).first()
            if current is None:
                return {"recorded": False, "reason": "not_current", "previous_status": None}
            previous = (
                conn.execute(
                    sa.text(
                        "SELECT last_check_at, status FROM certified_query_checks "
                        "WHERE certification_id = :id FOR UPDATE"
                    ),
                    {"id": certification_id},
                )
                .mappings()
                .first()
            )
            if previous is not None and previous["last_check_at"] >= started_at:
                return {"recorded": False, "reason": "superseded", "previous_status": previous["status"]}
            conn.execute(
                sa.text(
                    """
                    INSERT INTO certified_query_checks (certification_id, last_check_at, status, detail)
                    VALUES (:id, :at, :status, CAST(:detail AS JSONB))
                    ON CONFLICT (certification_id) DO UPDATE
                    SET last_check_at = EXCLUDED.last_check_at, status = EXCLUDED.status, detail = EXCLUDED.detail
                    """
                ),
                {
                    "id": certification_id,
                    "at": started_at,
                    "status": status,
                    "detail": json.dumps(detail) if detail is not None else None,
                },
            )
        return {
            "recorded": True,
            "reason": None,
            "previous_status": previous["status"] if previous is not None else None,
        }
