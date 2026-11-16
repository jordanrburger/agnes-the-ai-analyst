from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.knowledge_repository.reader import RepositoryReader

_COLUMNS = "id, user_id, glob, principal, surface, write_back, written_sha, created_at, cleared_at"


class KnowledgeRepositoryShareStopsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def open_stops(self, *, reader: RepositoryReader) -> list[dict[str, Any]]:
        user_id = reader.require_index_read()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT {_COLUMNS} FROM knowledge_repository_share_stops "
                    "WHERE user_id = :u AND cleared_at IS NULL ORDER BY created_at, id"
                ),
                {"u": user_id},
            ).mappings()
            return [dict(row) for row in rows]

    def cleared_stops(self, *, reader: RepositoryReader, days: int) -> list[dict[str, Any]]:
        user_id = reader.require_owner()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT {_COLUMNS} FROM knowledge_repository_share_stops "
                    "WHERE user_id = :u AND cleared_at IS NOT NULL "
                    "AND cleared_at >= now() - make_interval(days => :d) ORDER BY cleared_at DESC, id"
                ),
                {"u": user_id, "d": int(days)},
            ).mappings()
            return [dict(row) for row in rows]

    def add(
        self, *, reader: RepositoryReader, glob: str, principal: str | None, surface: str, write_back: str
    ) -> tuple[dict[str, Any], bool]:
        user_id = reader.require_owner()
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT 1 FROM knowledge_repositories WHERE user_id = :u FOR UPDATE"), {"u": user_id})
            existing = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM knowledge_repository_share_stops "
                        "WHERE user_id = :u AND glob = :g AND principal IS NOT DISTINCT FROM :p "
                        "AND cleared_at IS NULL ORDER BY created_at LIMIT 1"
                    ),
                    {"u": user_id, "g": glob, "p": principal},
                )
                .mappings()
                .first()
            )
            if existing is not None:
                return dict(existing), False
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO knowledge_repository_share_stops "
                        "(id, user_id, glob, principal, surface, write_back) "
                        f"VALUES (:id, :u, :g, :p, :s, :w) RETURNING {_COLUMNS}"
                    ),
                    {"id": uuid.uuid4().hex, "u": user_id, "g": glob, "p": principal, "s": surface, "w": write_back},
                )
                .mappings()
                .one()
            )
            return dict(row), True

    def clear(self, *, reader: RepositoryReader, stop_id: str) -> dict[str, Any] | None:
        user_id = reader.require_owner()
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "UPDATE knowledge_repository_share_stops SET cleared_at = now() "
                        "WHERE id = :id AND user_id = :u AND cleared_at IS NULL "
                        f"RETURNING {_COLUMNS}"
                    ),
                    {"id": stop_id, "u": user_id},
                )
                .mappings()
                .first()
            )
            return dict(row) if row is not None else None

    def pending_write_back(self, user_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT {_COLUMNS} FROM knowledge_repository_share_stops "
                    "WHERE user_id = :u AND cleared_at IS NULL AND write_back = 'pending' ORDER BY created_at, id"
                ),
                {"u": user_id},
            ).mappings()
            return [dict(row) for row in rows]

    def mark_write_back(self, user_id: str, stop_ids: list[str], state: str, written_sha: str | None) -> None:
        if not stop_ids:
            return
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE knowledge_repository_share_stops SET write_back = :w, written_sha = :sha "
                    "WHERE user_id = :u AND id = ANY(:ids) AND write_back = 'pending' AND cleared_at IS NULL"
                ),
                {"u": user_id, "ids": list(stop_ids), "w": state, "sha": written_sha},
            )
