from __future__ import annotations

import builtins
import hashlib
import re
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Engine

OPEN_PREDICATE = "kind = 'certification_request' AND status <> 'resolved'"
_NON_WORD = re.compile(r"[^\w\s]")
_FILE_RETRIES = 3


def normalize_description(text: str) -> str:
    return " ".join(_NON_WORD.sub(" ", text.lower()).split())


def dedup_key(metric_id: str | None, certified_query_id: str | None, description: str | None) -> str:
    if metric_id:
        return f"metric:{metric_id}"
    if certified_query_id:
        return f"query:{certified_query_id}"
    digest = hashlib.sha256(normalize_description(description or "").encode()).hexdigest()
    return f"desc:{digest}"


_SELECT = """
SELECT f.*,
       (SELECT count(*) FROM semantic_feedback_votes v WHERE v.feedback_id = f.id) AS votes,
       (SELECT count(*) FROM semantic_feedback_occurrences o WHERE o.feedback_id = f.id) AS occurrence_count
  FROM semantic_feedback f
"""


class RequestNotAuthorized(Exception):
    pass


class MergeTargetClosed(Exception):
    pass


class CertificationRequestsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def file(
        self,
        *,
        requester_user_id: str,
        question: str,
        metric_id: str | None = None,
        certified_query_id: str | None = None,
        proposed_metric_description: str | None = None,
        example_expected_value: str | None = None,
        occurrence: dict[str, Any] | None = None,
        authorize: Callable[[dict[str, Any]], bool] | None = None,
    ) -> dict[str, Any]:
        key = dedup_key(metric_id, certified_query_id, proposed_metric_description)
        for _ in range(_FILE_RETRIES):
            new_id = f"cr_{uuid4().hex[:16]}"
            with self._engine.begin() as conn:
                inserted = conn.execute(
                    sa.text(
                        f"""
                        INSERT INTO semantic_feedback
                          (id, kind, question, metric_id, certified_query_id, proposed_metric_description,
                           example_expected_value, requester_user_id, created_by, normalized_key,
                           status, created_at)
                        VALUES
                          (:id, 'certification_request', :question, :metric_id, :certified_query_id,
                           :description, :example, :requester, :requester, :key, 'open', current_timestamp)
                        ON CONFLICT (normalized_key) WHERE {OPEN_PREDICATE} DO NOTHING
                        RETURNING id
                        """
                    ),
                    {
                        "id": new_id,
                        "question": question,
                        "metric_id": metric_id,
                        "certified_query_id": certified_query_id,
                        "description": proposed_metric_description,
                        "example": example_expected_value,
                        "requester": requester_user_id,
                        "key": key,
                    },
                ).first()
                created = inserted is not None
                if created:
                    request_id = new_id
                else:
                    existing = (
                        conn.execute(
                            sa.text(
                                "SELECT * FROM semantic_feedback "
                                f"WHERE normalized_key = :key AND {OPEN_PREDICATE} FOR UPDATE"
                            ),
                            {"key": key},
                        )
                        .mappings()
                        .first()
                    )
                    if existing is None:
                        continue
                    if authorize is not None and not authorize(dict(existing)):
                        raise RequestNotAuthorized
                    request_id = existing["id"]
                voted = self._add_vote(conn, request_id, requester_user_id)
                if occurrence:
                    self._add_occurrence(conn, request_id, occurrence, requester_user_id)
            row = self.get(request_id)
            assert row is not None
            return {"request": row, "created": created, "voted": voted}
        raise RuntimeError("certification request filing did not settle")

    def _add_vote(self, conn: Any, request_id: str, user_id: str) -> bool:
        return (
            conn.execute(
                sa.text(
                    """
                    INSERT INTO semantic_feedback_votes (feedback_id, user_id, created_at)
                    VALUES (:id, :user, current_timestamp)
                    ON CONFLICT DO NOTHING
                    RETURNING feedback_id
                    """
                ),
                {"id": request_id, "user": user_id},
            ).first()
            is not None
        )

    def _add_occurrence(self, conn: Any, request_id: str, occurrence: dict[str, Any], user_id: str) -> None:
        conn.execute(
            sa.text(
                """
                INSERT INTO semantic_feedback_occurrences
                  (id, feedback_id, artifact_id, version_number, query_name, result_id, created_by, created_at)
                VALUES (:id, :fid, :artifact_id, :version_number, :query_name, :result_id, :user, current_timestamp)
                """
            ),
            {
                "id": f"fo_{uuid4().hex[:16]}",
                "fid": request_id,
                "artifact_id": occurrence["artifact_id"],
                "version_number": occurrence.get("version_number"),
                "query_name": occurrence.get("query_name"),
                "result_id": occurrence.get("result_id"),
                "user": user_id,
            },
        )

    def vote(self, request_id: str, user_id: str) -> bool | None:
        with self._engine.begin() as conn:
            open_row = conn.execute(
                sa.text(f"SELECT id FROM semantic_feedback WHERE id = :id AND {OPEN_PREDICATE} FOR SHARE"),
                {"id": request_id},
            ).first()
            if open_row is None:
                return None
            return self._add_vote(conn, request_id, user_id)

    def get(self, request_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"{_SELECT} WHERE f.id = :id AND f.kind = 'certification_request'"),
                    {"id": request_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def list(self, status: str | None = None) -> builtins.list[dict[str, Any]]:
        clauses = ["f.kind = 'certification_request'"]
        if status == "open":
            clauses.append("f.status <> 'resolved'")
        elif status == "resolved":
            clauses.append("f.status = 'resolved'")
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"{_SELECT} WHERE {' AND '.join(clauses)} "
                        "ORDER BY (f.status = 'resolved'), votes DESC, f.created_at ASC, f.id ASC"
                    )
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def voter_ids(self, request_id: str) -> builtins.list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT user_id FROM semantic_feedback_votes WHERE feedback_id = :id ORDER BY created_at"),
                {"id": request_id},
            ).all()
        return [r[0] for r in rows]

    def occurrences(self, request_id: str) -> builtins.list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM semantic_feedback_occurrences WHERE feedback_id = :id ORDER BY created_at, id"
                    ),
                    {"id": request_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def resolve(
        self,
        request_id: str,
        *,
        resolved_by: str,
        resolution_kind: str,
        resolution_ref: str | None = None,
        resolution_note: str | None = None,
    ) -> bool:
        with self._engine.begin() as conn:
            if resolution_kind == "duplicate" and resolution_ref:
                locked = {
                    row[0]: row[1]
                    for row in conn.execute(
                        sa.text(
                            "SELECT id, status FROM semantic_feedback "
                            "WHERE id IN (:a, :b) AND kind = 'certification_request' ORDER BY id FOR UPDATE"
                        ),
                        {"a": request_id, "b": resolution_ref},
                    ).all()
                }
                if locked.get(request_id, "resolved") == "resolved":
                    return False
                if resolution_ref == request_id or locked.get(resolution_ref, "resolved") == "resolved":
                    raise MergeTargetClosed
            updated = conn.execute(
                sa.text(
                    """
                    UPDATE semantic_feedback
                       SET status = 'resolved',
                           resolved_by = :by,
                           resolved_at = current_timestamp,
                           resolution_kind = :kind,
                           resolution_ref = :ref,
                           resolution_note = :note
                     WHERE id = :id
                       AND kind = 'certification_request'
                       AND status <> 'resolved'
                    """
                ),
                {
                    "id": request_id,
                    "by": resolved_by,
                    "kind": resolution_kind,
                    "ref": resolution_ref,
                    "note": resolution_note,
                },
            )
            if not updated.rowcount:
                return False
            if resolution_kind == "duplicate" and resolution_ref:
                conn.execute(
                    sa.text(
                        """
                        INSERT INTO semantic_feedback_votes (feedback_id, user_id, created_at)
                        SELECT :target, user_id, created_at FROM semantic_feedback_votes WHERE feedback_id = :id
                        ON CONFLICT DO NOTHING
                        """
                    ),
                    {"target": resolution_ref, "id": request_id},
                )
                conn.execute(
                    sa.text(
                        """
                        INSERT INTO semantic_feedback_occurrences
                          (id, feedback_id, artifact_id, version_number, query_name, result_id, created_by, created_at)
                        SELECT 'fo_' || substr(md5(random()::text || id), 1, 16), :target, artifact_id,
                               version_number, query_name, result_id, created_by, created_at
                          FROM semantic_feedback_occurrences WHERE feedback_id = :id
                        """
                    ),
                    {"target": resolution_ref, "id": request_id},
                )
        return True

    def capability_evidence(
        self, *, since: Any, limit: int, holder_id: str | None = None, receiver_id: str | None = None
    ) -> builtins.list[dict[str, Any]]:
        from src.repositories.capability_evidence_pg import live_person_sql

        clauses = [
            "f.kind = 'certification_request'",
            "f.status = 'resolved'",
            "f.resolution_kind IN ('approved_metric', 'certified_query')",
            "f.resolved_at >= :since",
            "f.requester_user_id IS NOT NULL",
            "f.resolved_by IS NOT NULL",
            "f.requester_user_id <> f.resolved_by",
            live_person_sql("f.requester_user_id"),
            live_person_sql("f.resolved_by"),
        ]
        params: dict[str, Any] = {"since": since, "limit": max(1, int(limit))}
        if holder_id is not None:
            clauses.append("f.resolved_by = :holder")
            params["holder"] = holder_id
        if receiver_id is not None:
            clauses.append("f.requester_user_id = :receiver")
            params["receiver"] = receiver_id
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT f.id AS ref, f.resolved_by AS holder_id, f.requester_user_id AS receiver_user_id, "
                        "f.resolved_at AS occurred_at FROM semantic_feedback f "
                        f"WHERE {' AND '.join(clauses)} ORDER BY f.resolved_at DESC, f.id LIMIT :limit"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]
