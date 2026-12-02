from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_KEY = "artifact_id = :a AND version_number = :v AND page_key = :p AND reader_kind = :k AND reader_id = :r"
_UNSENT = (
    "(SELECT count(*) FROM jsonb_each(d.fields) AS f(key, value) "
    "WHERE COALESCE(f.value ->> 'deleted', 'false') <> 'true' AND COALESCE(f.value ->> 'v', '') <> '' "
    "AND left(encode(sha256(convert_to(f.value ->> 'v', 'UTF8')), 'hex'), 32) IS DISTINCT FROM ("
    "SELECT r.fields ->> f.key FROM artifact_response_receipts r WHERE r.artifact_id = d.artifact_id "
    "AND r.reader_kind = d.reader_kind AND r.reader_id = d.reader_id AND r.version_number = d.version_number "
    "AND r.page_key = d.page_key AND (r.fields -> f.key) IS NOT NULL "
    "ORDER BY r.created_at DESC, r.ref DESC LIMIT 1))"
)
_LIVE = (
    "((d.page_key = '' AND EXISTS (SELECT 1 FROM artifact_versions v WHERE v.artifact_id = d.artifact_id "
    "AND v.number = d.version_number AND v.state = 'live')) OR (d.page_key <> '' AND EXISTS ("
    "SELECT 1 FROM artifact_page_versions pv JOIN artifact_pages pg ON pg.id = pv.page_id "
    "WHERE pg.artifact_id = d.artifact_id AND pg.trashed_at IS NULL AND pv.page_id = d.page_key "
    "AND pv.number = d.version_number AND pv.state = 'live')))"
)


def _params(artifact_id: str, version: int, page: str, kind: str, reader_id: str) -> dict[str, Any]:
    return {"a": artifact_id, "v": int(version), "p": page, "k": kind, "r": reader_id}


def _fields(raw: Any) -> dict[str, Any]:
    if isinstance(raw, str):
        raw = json.loads(raw)
    return dict(raw) if isinstance(raw, dict) else {}


class ArtifactReaderDraftsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def get(self, artifact_id: str, version: int, page: str, kind: str, reader_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT fields, updated_at FROM artifact_reader_drafts WHERE {_KEY}"),
                    _params(artifact_id, version, page, kind, reader_id),
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        return {"fields": _fields(row["fields"]), "updated_at": row["updated_at"]}

    @staticmethod
    def lock_in(
        conn: Connection, artifact_id: str, version: int, page: str, kind: str, reader_id: str
    ) -> dict[str, Any]:
        row = (
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_reader_drafts (artifact_id, version_number, page_key, reader_kind, reader_id) "
                    "VALUES (:a, :v, :p, :k, :r) "
                    "ON CONFLICT (artifact_id, version_number, page_key, reader_kind, reader_id) "
                    "DO UPDATE SET fields = artifact_reader_drafts.fields RETURNING fields"
                ),
                _params(artifact_id, version, page, kind, reader_id),
            )
            .mappings()
            .one()
        )
        return _fields(row["fields"])

    @staticmethod
    def write_in(
        conn: Connection, artifact_id: str, version: int, page: str, kind: str, reader_id: str, fields: dict[str, Any]
    ) -> None:
        params = _params(artifact_id, version, page, kind, reader_id)
        if not fields:
            conn.execute(sa.text(f"DELETE FROM artifact_reader_drafts WHERE {_KEY}"), params)
            return
        written = conn.execute(
            sa.text(f"UPDATE artifact_reader_drafts SET fields = CAST(:f AS jsonb), updated_at = now() WHERE {_KEY}"),
            {**params, "f": json.dumps(fields, ensure_ascii=False)},
        )
        if written.rowcount != 1:
            from src.artifacts.errors import ArtifactError

            raise ArtifactError("draft_busy", 409, "the answers were not kept; try again")

    @staticmethod
    def delete_in(conn: Connection, artifact_id: str, version: int, page: str, kind: str, reader_id: str) -> bool:
        result = conn.execute(
            sa.text(f"DELETE FROM artifact_reader_drafts WHERE {_KEY}"),
            _params(artifact_id, version, page, kind, reader_id),
        )
        return bool(result.rowcount)

    @staticmethod
    def delete_reader_in(conn: Connection, kind: str, reader_id: str) -> int:
        result = conn.execute(
            sa.text("DELETE FROM artifact_reader_drafts WHERE reader_kind = :k AND reader_id = :r"),
            {"k": kind, "r": reader_id},
        )
        return int(result.rowcount or 0)

    def delete_reader(self, kind: str, reader_id: str) -> int:
        with self.engine.begin() as conn:
            return self.delete_reader_in(conn, kind, reader_id)

    def unsent(
        self, artifact_id: str, kind: str, reader_id: str, *, after: tuple[int, str] | None, limit: int
    ) -> list[dict[str, Any]]:
        keyset = ""
        params: dict[str, Any] = {"a": artifact_id, "k": kind, "r": reader_id, "n": int(limit)}
        if after is not None:
            keyset = "AND (d.version_number < :cv OR (d.version_number = :cv AND d.page_key > :cp)) "
            params.update({"cv": int(after[0]), "cp": after[1]})
        with self.engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT * FROM (SELECT d.version_number, d.page_key, d.updated_at, {_UNSENT} AS unsent "
                        "FROM artifact_reader_drafts d WHERE d.artifact_id = :a AND d.reader_kind = :k "
                        f"AND d.reader_id = :r {keyset}AND {_LIVE}) AS t WHERE t.unsent > 0 "
                        "ORDER BY t.version_number DESC, t.page_key ASC LIMIT :n"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        return [dict(row) for row in rows]

    def prune_older_than(self, days: int, *, batch: int = 5000, batches: int = 20) -> int:
        removed = 0
        for _ in range(max(1, int(batches))):
            with self.engine.begin() as conn:
                result = conn.execute(
                    sa.text(
                        "DELETE FROM artifact_reader_drafts WHERE ctid IN (SELECT ctid FROM artifact_reader_drafts "
                        "WHERE updated_at < now() - make_interval(days => CAST(:d AS INTEGER)) LIMIT :n)"
                    ),
                    {"d": int(days), "n": int(batch)},
                )
            count = int(result.rowcount or 0)
            removed += count
            if count < batch:
                break
        return removed
