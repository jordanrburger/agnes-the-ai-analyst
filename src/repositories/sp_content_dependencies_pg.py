from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.models.sharepoint_access import SpContentDependency

RECORD_LEGACY = "legacy"
RECORD_NONE = "none"
RECORD_FILE = "file"
RECORD_UNKNOWN = "unknown"


class SpContentDependenciesPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._table = SpContentDependency.__table__

    @contextmanager
    def _write(self, conn: Connection | None) -> Iterator[Connection]:
        if conn is not None:
            yield conn
            return
        with self._engine.begin() as own:
            yield own

    def record(
        self, subject_kind: str, subject_id: str, files: Sequence[tuple[str, str]], conn: Connection | None = None
    ) -> None:
        t = self._table
        with self._write(conn) as conn:
            conn.execute(sa.delete(t).where(t.c.subject_kind == subject_kind, t.c.subject_id == subject_id))
            if files:
                rows = [
                    {
                        "subject_kind": subject_kind,
                        "subject_id": subject_id,
                        "record_kind": RECORD_FILE,
                        "corpus_file_id": file_id,
                        "sha256": sha256,
                    }
                    for file_id, sha256 in dict.fromkeys(files)
                ]
            else:
                rows = [{"subject_kind": subject_kind, "subject_id": subject_id, "record_kind": RECORD_NONE}]
            conn.execute(sa.insert(t), rows)

    def forget(self, subject_kind: str, subject_id: str) -> None:
        t = self._table
        with self._engine.begin() as conn:
            conn.execute(sa.delete(t).where(t.c.subject_kind == subject_kind, t.c.subject_id == subject_id))

    def states_for(self, subject_kind: str, ids: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
        wanted = list(dict.fromkeys(ids))
        if not wanted:
            return {}
        t = self._table
        stmt = (
            sa.select(t.c.subject_id, t.c.record_kind, t.c.corpus_file_id, t.c.sha256)
            .where(t.c.subject_kind == subject_kind, t.c.subject_id.in_(wanted))
            .order_by(t.c.id)
        )
        states: dict[str, list[dict[str, Any]]] = {}
        with self._engine.connect() as conn:
            for row in conn.execute(stmt).mappings():
                states.setdefault(row["subject_id"], []).append(
                    {
                        "record_kind": row["record_kind"],
                        "corpus_file_id": row["corpus_file_id"],
                        "sha256": row["sha256"],
                    }
                )
        return states

    def turn_ids_for_sessions(self, session_ids: Sequence[str]) -> tuple[list[str], bool]:
        query = sa.text(
            "SELECT DISTINCT session_id, turn_id, role FROM chat_messages "
            "WHERE session_id = ANY(:session_ids) AND (turn_id IS NOT NULL OR role = 'user')"
        )
        with self._engine.connect() as conn:
            rows = conn.execute(query, {"session_ids": list(session_ids)}).all()
        turn_ids = sorted({row[1] for row in rows if row[1]})
        seen = {row[0] for row in rows}
        untracked = any(row[1] is None for row in rows) or not set(session_ids) <= seen
        return turn_ids, untracked

    def sharepoint_files(self, file_ids: Sequence[str]) -> list[tuple[str, str]]:
        if not file_ids:
            return []
        query = sa.text(
            "SELECT id, sha256 FROM corpus_files WHERE id = ANY(:file_ids) AND sp_origin = 'sharepoint' ORDER BY id"
        )
        with self._engine.connect() as conn:
            return [(row[0], row[1]) for row in conn.execute(query, {"file_ids": list(file_ids)})]
