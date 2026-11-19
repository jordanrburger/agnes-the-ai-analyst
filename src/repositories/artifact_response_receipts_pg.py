from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine


def _fields(raw: Any) -> dict[str, Any]:
    if isinstance(raw, str):
        raw = json.loads(raw)
    return dict(raw) if isinstance(raw, dict) else {}


class ArtifactResponseReceiptsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def get(self, artifact_id: str, kind: str, reader_id: str, ref: str) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT ref, version_number, page_key, thread_id, fields, fingerprint, created_at "
                        "FROM artifact_response_receipts "
                        "WHERE artifact_id = :a AND reader_kind = :k AND reader_id = :r AND ref = :ref"
                    ),
                    {"a": artifact_id, "k": kind, "r": reader_id, "ref": ref},
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        return {**dict(row), "fields": _fields(row["fields"])}

    @staticmethod
    def insert_in(
        conn: Connection,
        *,
        artifact_id: str,
        kind: str,
        reader_id: str,
        ref: str,
        version: int,
        page: str,
        thread_id: str,
        fields: dict[str, str],
        fingerprint: str,
    ) -> bool:
        written = conn.execute(
            sa.text(
                "INSERT INTO artifact_response_receipts "
                "(artifact_id, reader_kind, reader_id, ref, version_number, page_key, thread_id, fields, fingerprint) "
                "VALUES (:a, :k, :r, :ref, :v, :p, :t, CAST(:f AS jsonb), :fp) "
                "ON CONFLICT (artifact_id, reader_kind, reader_id, ref) DO NOTHING RETURNING ref"
            ),
            {
                "a": artifact_id,
                "k": kind,
                "r": reader_id,
                "ref": ref,
                "v": int(version),
                "p": page,
                "t": thread_id,
                "f": json.dumps(fields, ensure_ascii=False),
                "fp": fingerprint,
            },
        ).first()
        return written is not None

    def sent(self, artifact_id: str, version: int, page: str, kind: str, reader_id: str) -> dict[str, str]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT DISTINCT ON (f.key) f.key, f.value FROM artifact_response_receipts r, "
                    "jsonb_each_text(r.fields) AS f(key, value) "
                    "WHERE r.artifact_id = :a AND r.reader_kind = :k AND r.reader_id = :r "
                    "AND r.version_number = :v AND r.page_key = :p "
                    "ORDER BY f.key, r.created_at DESC, r.ref DESC"
                ),
                {"a": artifact_id, "k": kind, "r": reader_id, "v": int(version), "p": page},
            ).all()
        return {str(row[0]): str(row[1]) for row in rows}

    def sent_rev(self, artifact_id: str, version: int, page: str, kind: str, reader_id: str) -> int:
        with self.engine.connect() as conn:
            count = conn.execute(
                sa.text(
                    "SELECT count(*) FROM artifact_response_receipts "
                    "WHERE artifact_id = :a AND reader_kind = :k AND reader_id = :r "
                    "AND version_number = :v AND page_key = :p"
                ),
                {"a": artifact_id, "k": kind, "r": reader_id, "v": int(version), "p": page},
            ).scalar()
        return int(count or 0)

    @staticmethod
    def delete_reader_in(conn: Connection, kind: str, reader_id: str) -> int:
        result = conn.execute(
            sa.text("DELETE FROM artifact_response_receipts WHERE reader_kind = :k AND reader_id = :r"),
            {"k": kind, "r": reader_id},
        )
        return int(result.rowcount or 0)

    def delete_reader(self, kind: str, reader_id: str) -> int:
        with self.engine.begin() as conn:
            return self.delete_reader_in(conn, kind, reader_id)

    def prune_older_than(self, days: int, *, batch: int = 5000, batches: int = 20) -> int:
        removed = 0
        for _ in range(max(1, int(batches))):
            with self.engine.begin() as conn:
                result = conn.execute(
                    sa.text(
                        "DELETE FROM artifact_response_receipts WHERE ctid IN (SELECT ctid FROM "
                        "artifact_response_receipts WHERE created_at < now() - make_interval(days => CAST(:d AS INTEGER)) "
                        "LIMIT :n)"
                    ),
                    {"d": int(days), "n": int(batch)},
                )
            count = int(result.rowcount or 0)
            removed += count
            if count < batch:
                break
        return removed
