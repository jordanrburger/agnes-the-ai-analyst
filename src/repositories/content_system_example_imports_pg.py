from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_LOCK_NAME = "content_system_example_imports"


class ImportBusy(RuntimeError):
    pass


class ContentSystemExampleImportsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    @contextmanager
    def import_lock(self) -> Iterator[None]:
        with self._engine.begin() as conn:
            acquired = conn.execute(
                sa.text("SELECT pg_try_advisory_xact_lock(hashtext(:name))"), {"name": _LOCK_NAME}
            ).scalar()
            if not acquired:
                raise ImportBusy(_LOCK_NAME)
            yield

    def find_live_artifacts_by_keyword(self, keyword: str, html_sha256: str) -> list[str]:
        with self._engine.connect() as conn:
            found = conn.execute(
                sa.text(
                    "SELECT a.id FROM artifacts a JOIN artifact_versions v ON v.artifact_id = a.id "
                    "WHERE v.state = 'live' AND a.status <> 'trashed' AND a.import_state IS NULL "
                    "AND v.html_sha256 = :sha AND v.keywords @> CAST(:kw AS jsonb) GROUP BY a.id, a.created_at ORDER BY a.created_at, a.id"
                ),
                {"kw": json.dumps([keyword]), "sha": html_sha256},
            ).scalars()
            return [str(i) for i in found]

    def get(self, example_slug: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM content_system_example_imports WHERE example_slug = :slug"),
                    {"slug": example_slug},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def list(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT * FROM content_system_example_imports ORDER BY example_slug")
            ).mappings()
            return [dict(r) for r in rows]

    def upsert(
        self,
        example_slug: str,
        artifact_id: str,
        version_number: int,
        content_digest: str,
        imported_by: str,
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO content_system_example_imports "
                    "(example_slug, artifact_id, imported_version_number, content_digest, imported_by) "
                    "VALUES (:slug, :artifact_id, :version, :digest, :by) "
                    "ON CONFLICT (example_slug) DO UPDATE SET artifact_id = EXCLUDED.artifact_id, "
                    "imported_version_number = EXCLUDED.imported_version_number, "
                    "content_digest = EXCLUDED.content_digest, imported_by = EXCLUDED.imported_by, "
                    "imported_at = CURRENT_TIMESTAMP"
                ),
                {
                    "slug": example_slug,
                    "artifact_id": artifact_id,
                    "version": version_number,
                    "digest": content_digest,
                    "by": imported_by,
                },
            )
