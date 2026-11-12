from __future__ import annotations

import json
import secrets
from collections.abc import Mapping, Sequence
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

FLAG_KINDS = frozenset({"table_row", "amount", "id", "person"})
_FLAG_OFFSETS = ("start", "end", "unit", "unit_start", "unit_end")
_FLAG_FIELDS = frozenset({"kind", "table", *_FLAG_OFFSETS})
_TABLE_FIELDS = {"table": int, "rows": int, "rows_quoted": int, "rows_tied": int, "columns": int, "layout": str}
_PART_FIELDS = ("part", "rows", "rows_tied")
_JSON_FIELDS = ("flag_counts", "flags", "tables", "parts", "second_pass")
_LAYOUT_CHARS = frozenset("0123456789abcdef")


class CoverageNotOffsets(ValueError):
    pass


def _int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise CoverageNotOffsets("coverage manifests store integers only")
    return value


def offsets_only_flags(flags: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for flag in flags:
        if not set(flag) <= _FLAG_FIELDS:
            raise CoverageNotOffsets(f"a coverage flag holds only {sorted(_FLAG_FIELDS)}")
        kind = flag.get("kind")
        if kind not in FLAG_KINDS:
            raise CoverageNotOffsets(f"unknown coverage flag kind {kind!r}")
        table = flag.get("table")
        out.append(
            {
                "kind": kind,
                **{key: _int(flag.get(key)) for key in _FLAG_OFFSETS},
                "table": None if table is None else _int(table),
            }
        )
    return out


def _tables(tables: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for table in tables:
        row: dict[str, Any] = {}
        for key, kind in _TABLE_FIELDS.items():
            if key not in table:
                continue
            value = table[key]
            if kind is str:
                if not isinstance(value, str) or len(value) > 64 or not set(value) <= _LAYOUT_CHARS:
                    raise CoverageNotOffsets("a table layout is a hex fingerprint")
                row[key] = value
            else:
                row[key] = _int(value)
        out.append(row)
    return out


def _decode(row: Mapping[Any, Any]) -> dict[str, Any]:
    out = dict(row)
    for key in _JSON_FIELDS:
        if isinstance(out.get(key), str):
            out[key] = json.loads(out[key])
    return out


class ExtractionCoveragePgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def record(
        self,
        *,
        connection_id: str,
        file_id: str,
        content_sha256: str,
        job_id: str,
        manifest: Mapping[str, Any],
    ) -> str:
        flags = offsets_only_flags(manifest.get("flags") or ())
        flag_counts = {str(kind): _int(n) for kind, n in (manifest.get("flag_counts") or {}).items()}
        if not set(flag_counts) <= FLAG_KINDS:
            raise CoverageNotOffsets("unknown coverage flag kind in flag_counts")
        parts = [{key: _int(part[key]) for key in _PART_FIELDS} for part in manifest.get("parts") or ()]
        params = {
            "id": secrets.token_hex(16),
            "connection_id": connection_id,
            "file_id": file_id,
            "content_sha256": content_sha256,
            "job_id": job_id,
            **{key: _int(manifest.get(key) or 0) for key in ("chars", "units", "rows", "rows_quoted", "rows_tied")},
            "flagged_units": _int(manifest.get("flagged_units") or 0),
            "flag_counts": json.dumps(flag_counts),
            "flags": json.dumps(flags),
            "tables": json.dumps(_tables(manifest.get("tables") or ())),
            "parts": json.dumps(parts),
        }
        query = sa.text(
            "INSERT INTO extraction_coverage (id, connection_id, file_id, content_sha256, job_id, chars, units, "
            "rows, rows_quoted, rows_tied, flagged_units, flag_counts, flags, tables, parts) VALUES (:id, "
            ":connection_id, :file_id, :content_sha256, :job_id, :chars, :units, :rows, :rows_quoted, :rows_tied, "
            ":flagged_units, CAST(:flag_counts AS JSONB), CAST(:flags AS JSONB), CAST(:tables AS JSONB), "
            "CAST(:parts AS JSONB)) ON CONFLICT ON CONSTRAINT uq_extraction_coverage_key DO UPDATE SET "
            "chars = EXCLUDED.chars, units = EXCLUDED.units, rows = EXCLUDED.rows, "
            "rows_quoted = EXCLUDED.rows_quoted, rows_tied = EXCLUDED.rows_tied, "
            "flagged_units = EXCLUDED.flagged_units, flag_counts = EXCLUDED.flag_counts, flags = EXCLUDED.flags, "
            "tables = EXCLUDED.tables, parts = EXCLUDED.parts, second_pass = NULL, created_at = CURRENT_TIMESTAMP "
            "RETURNING id"
        )
        older = sa.text(
            "DELETE FROM extraction_coverage WHERE connection_id = :connection_id AND file_id = :file_id AND id <> :id"
        )
        with self._engine.begin() as conn:
            coverage_id = str(conn.execute(query, params).scalar_one())
            conn.execute(older, {"connection_id": connection_id, "file_id": file_id, "id": coverage_id})
            return coverage_id

    def delete(self, coverage_id: str) -> bool:
        query = sa.text("DELETE FROM extraction_coverage WHERE id = :id")
        with self._engine.begin() as conn:
            return conn.execute(query, {"id": coverage_id}).rowcount > 0

    def record_second_pass(self, coverage_id: str, state: Mapping[str, Any]) -> bool:
        query = sa.text("UPDATE extraction_coverage SET second_pass = CAST(:state AS JSONB) WHERE id = :id")
        with self._engine.begin() as conn:
            return conn.execute(query, {"id": coverage_id, "state": json.dumps(dict(state))}).rowcount > 0

    def latest_for_file(self, scope: Any, file_id: str) -> dict[str, Any] | None:
        files = scope.readable_files("rs_f")
        query = sa.text(
            f"SELECT ec.* FROM extraction_coverage ec JOIN {files.text} ON rs_f.id = ec.file_id "
            "WHERE ec.file_id = :rs_coverage_file ORDER BY ec.created_at DESC, ec.id DESC LIMIT 1"
        )
        with self._engine.connect() as conn:
            row = conn.execute(query, {**files.params, "rs_coverage_file": file_id}).mappings().first()
        return _decode(row) if row is not None else None

    def for_job(self, job_id: str) -> list[dict[str, Any]]:
        query = sa.text("SELECT * FROM extraction_coverage WHERE job_id = :job_id ORDER BY file_id")
        with self._engine.connect() as conn:
            return [_decode(row) for row in conn.execute(query, {"job_id": job_id}).mappings().all()]
