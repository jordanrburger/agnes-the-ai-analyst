from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.knowledge_repository.reader import RepositoryReader

_OWNER_COLUMNS = "user_id, created_at, head_sha, size_bytes, last_push_at, indexed_sha, local_only_paths"
_METADATA_COLUMNS = "user_id, created_at, size_bytes, last_push_at, indexed_sha"


def _paths(value: Any) -> list[str]:
    if isinstance(value, str):
        value = json.loads(value)
    return [str(item) for item in value or []]


class KnowledgeRepositoriesPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, *, reader: RepositoryReader) -> dict[str, Any] | None:
        user_id = reader.require_owner()
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT {_OWNER_COLUMNS} FROM knowledge_repositories WHERE user_id = :u"),
                    {"u": user_id},
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        out = dict(row)
        out["local_only_paths"] = _paths(out["local_only_paths"])
        return out

    def index_state(self, *, reader: RepositoryReader) -> dict[str, Any] | None:
        user_id = reader.require_indexer()
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT user_id, head_sha, indexed_sha, local_only_paths FROM knowledge_repositories "
                        "WHERE user_id = :u"
                    ),
                    {"u": user_id},
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        out = dict(row)
        out["local_only_paths"] = _paths(out["local_only_paths"])
        return out

    def capture_state(self, *, reader: RepositoryReader) -> dict[str, Any] | None:
        user_id = reader.require_capture()
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT user_id, indexed_sha, capture_sha FROM knowledge_repositories WHERE user_id = :u"),
                    {"u": user_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row is not None else None

    def set_capture_sha(self, user_id: str, capture_sha: str | None) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE knowledge_repositories SET capture_sha = :s WHERE user_id = :u"),
                {"u": user_id, "s": capture_sha},
            )

    def set_indexed_sha(self, user_id: str, indexed_sha: str | None) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE knowledge_repositories SET indexed_sha = :s WHERE user_id = :u"),
                {"u": user_id, "s": indexed_sha},
            )

    def metadata(self, *, reader: RepositoryReader) -> list[dict[str, Any]]:
        reader.require_metadata()
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_METADATA_COLUMNS} FROM knowledge_repositories ORDER BY last_push_at DESC NULLS LAST, user_id"
                    )
                )
                .mappings()
                .all()
            )
        return [dict(row) for row in rows]

    def create(self, user_id: str, local_only_paths: list[str]) -> bool:
        with self._engine.begin() as conn:
            inserted = conn.execute(
                sa.text(
                    "INSERT INTO knowledge_repositories (user_id, local_only_paths) "
                    "VALUES (:u, CAST(:p AS jsonb)) ON CONFLICT (user_id) DO NOTHING"
                ),
                {"u": user_id, "p": json.dumps(local_only_paths)},
            )
        return bool(inserted.rowcount)

    def record_push(self, user_id: str, *, head_sha: str | None, size_bytes: int) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE knowledge_repositories SET head_sha = :h, size_bytes = :s, last_push_at = :t "
                    "WHERE user_id = :u"
                ),
                {"u": user_id, "h": head_sha, "s": size_bytes, "t": datetime.now(UTC)},
            )

    def set_head(self, user_id: str, *, head_sha: str | None, size_bytes: int) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE knowledge_repositories SET head_sha = :h, size_bytes = :s WHERE user_id = :u"),
                {"u": user_id, "h": head_sha, "s": size_bytes},
            )

    def set_local_only_paths(
        self, user_id: str, local_only_paths: list[str], *, head_sha: str | None, size_bytes: int
    ) -> bool:
        with self._engine.begin() as conn:
            updated = conn.execute(
                sa.text(
                    "UPDATE knowledge_repositories SET local_only_paths = CAST(:p AS jsonb), head_sha = :h, "
                    "size_bytes = :s WHERE user_id = :u"
                ),
                {"u": user_id, "p": json.dumps(local_only_paths), "h": head_sha, "s": size_bytes},
            )
        return bool(updated.rowcount)

    def delete(self, user_id: str, *, conn: Any = None) -> bool:
        if conn is not None:
            return bool(_delete_repository(conn, user_id))
        with self._engine.begin() as owned:
            return bool(_delete_repository(owned, user_id))


def _delete_repository(conn: Any, user_id: str) -> int:
    deleted = conn.execute(sa.text("DELETE FROM knowledge_repositories WHERE user_id = :u"), {"u": user_id})
    return int(deleted.rowcount or 0)
