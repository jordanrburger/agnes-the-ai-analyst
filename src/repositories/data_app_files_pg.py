from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_COLUMNS = "app_id, path, content_type, size_bytes, sha256, uploaded_by, uploaded_at, updated_at"


class FilesQuotaExceeded(Exception):
    def __init__(self, code: str, **detail: Any) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


class DataAppFilesPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @contextmanager
    def path_lock(self, app_id: str, path: str) -> Iterator[Connection]:
        key = f"files:{app_id}:{path}"
        conn = self._engine.connect()
        try:
            conn.execute(sa.text("SELECT pg_advisory_lock(hashtextextended(:key, 0))"), {"key": key})
            conn.commit()
            yield conn
        finally:
            conn.execute(sa.text("SELECT pg_advisory_unlock(hashtextextended(:key, 0))"), {"key": key})
            conn.commit()
            conn.close()

    def upsert(
        self,
        *,
        app_id: str,
        path: str,
        content_type: str,
        size_bytes: int,
        sha256: str,
        uploaded_by: str,
        max_files: int,
        max_total_bytes: int,
        conn: Connection | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        def _run(c: Connection) -> tuple[dict[str, Any], dict[str, Any] | None]:
            c.execute(sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:app_id, 0))"), {"app_id": app_id})
            previous = (
                c.execute(
                    sa.text(f"SELECT {_COLUMNS} FROM data_app_files WHERE app_id = :app_id AND path = :path"),
                    {"app_id": app_id, "path": path},
                )
                .mappings()
                .first()
            )
            count, total = c.execute(
                sa.text("SELECT COUNT(*), COALESCE(SUM(size_bytes), 0) FROM data_app_files WHERE app_id = :app_id"),
                {"app_id": app_id},
            ).one()
            prospective_count = int(count) + (0 if previous else 1)
            prospective_total = int(total) - (int(previous["size_bytes"]) if previous else 0) + size_bytes
            if prospective_count > max_files:
                raise FilesQuotaExceeded("files_quota_exceeded", quota="files", limit=max_files, current=int(count))
            if prospective_total > max_total_bytes:
                raise FilesQuotaExceeded(
                    "files_quota_exceeded", quota="bytes", limit=max_total_bytes, current=int(total)
                )
            row = (
                c.execute(
                    sa.text(
                        f"""
                        INSERT INTO data_app_files
                          (app_id, path, content_type, size_bytes, sha256, uploaded_by)
                        VALUES
                          (:app_id, :path, :content_type, :size_bytes, :sha256, :uploaded_by)
                        ON CONFLICT (app_id, path) DO UPDATE SET
                          content_type = EXCLUDED.content_type,
                          size_bytes = EXCLUDED.size_bytes,
                          sha256 = EXCLUDED.sha256,
                          uploaded_by = EXCLUDED.uploaded_by,
                          updated_at = now()
                        RETURNING {_COLUMNS}
                        """
                    ),
                    {
                        "app_id": app_id,
                        "path": path,
                        "content_type": content_type,
                        "size_bytes": size_bytes,
                        "sha256": sha256,
                        "uploaded_by": uploaded_by,
                    },
                )
                .mappings()
                .one()
            )
            return dict(row), (dict(previous) if previous else None)

        if conn is not None:
            result = _run(conn)
            conn.commit()
            return result
        with self._engine.begin() as c:
            return _run(c)

    def restore(self, row: dict[str, Any], *, conn: Connection | None = None) -> None:
        def _run(c: Connection) -> None:
            c.execute(
                sa.text(
                    """
                    UPDATE data_app_files SET
                      content_type = :content_type, size_bytes = :size_bytes, sha256 = :sha256,
                      uploaded_by = :uploaded_by, uploaded_at = :uploaded_at, updated_at = :updated_at
                    WHERE app_id = :app_id AND path = :path
                    """
                ),
                {k: row[k] for k in row},
            )

        if conn is not None:
            _run(conn)
            conn.commit()
            return
        with self._engine.begin() as c:
            _run(c)

    def get(self, app_id: str, path: str, *, conn: Connection | None = None) -> dict[str, Any] | None:
        def _run(c: Connection) -> dict[str, Any] | None:
            row = (
                c.execute(
                    sa.text(f"SELECT {_COLUMNS} FROM data_app_files WHERE app_id = :app_id AND path = :path"),
                    {"app_id": app_id, "path": path},
                )
                .mappings()
                .first()
            )
            return dict(row) if row else None

        if conn is not None:
            result = _run(conn)
            conn.commit()
            return result
        with self._engine.connect() as c:
            return _run(c)

    def list_for_app(self, app_id: str, *, prefix: str = "", limit: int | None = None) -> list[dict[str, Any]]:
        clauses = ["app_id = :app_id"]
        params: dict[str, Any] = {"app_id": app_id}
        if prefix:
            clauses.append("(path = :prefix OR path LIKE :like ESCAPE '\\')")
            params["prefix"] = prefix
            escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            params["like"] = escaped + "/%"
        sql = f"SELECT {_COLUMNS} FROM data_app_files WHERE {' AND '.join(clauses)} ORDER BY path ASC"
        if limit is not None:
            sql += " LIMIT :limit"
            params["limit"] = limit
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), params).mappings().all()
        return [dict(r) for r in rows]

    def totals(self, app_id: str) -> dict[str, int]:
        with self._engine.connect() as conn:
            count, total = conn.execute(
                sa.text("SELECT COUNT(*), COALESCE(SUM(size_bytes), 0) FROM data_app_files WHERE app_id = :app_id"),
                {"app_id": app_id},
            ).one()
        return {"count": int(count), "total_bytes": int(total)}

    def delete(self, app_id: str, path: str, *, conn: Connection | None = None) -> bool:
        def _run(c: Connection) -> bool:
            result = c.execute(
                sa.text("DELETE FROM data_app_files WHERE app_id = :app_id AND path = :path"),
                {"app_id": app_id, "path": path},
            )
            return result.rowcount > 0

        if conn is not None:
            result = _run(conn)
            conn.commit()
            return result
        with self._engine.begin() as c:
            return _run(c)

    def list_app_ids(self) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text("SELECT DISTINCT app_id FROM data_app_files ORDER BY app_id")).all()
        return [r[0] for r in rows]
