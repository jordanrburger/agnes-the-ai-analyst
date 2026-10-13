from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine

from src.models.sharepoint_access import SpContentDependency

RECORD_LEGACY = "legacy"
RECORD_NONE = "none"
RECORD_FILE = "file"
RECORD_UNKNOWN = "unknown"


class SpContentDependenciesPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._table = SpContentDependency.__table__

    def record(self, subject_kind: str, subject_id: str, files: Sequence[tuple[str, str]]) -> None:
        t = self._table
        with self._engine.begin() as conn:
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

    def add(self, subject_kind: str, subject_id: str, files: Sequence[tuple[str, str]], *, anchored: bool) -> bool:
        t = self._table
        with self._engine.begin() as conn:
            if not files:
                stmt = pg_insert(t).values(subject_kind=subject_kind, subject_id=subject_id, record_kind=RECORD_NONE)
                conn.execute(
                    stmt.on_conflict_do_nothing(
                        index_elements=[t.c.subject_kind, t.c.subject_id],
                        index_where=t.c.corpus_file_id.is_(None),
                    )
                )
                return True
            if anchored and not self._has_anchor(conn, subject_kind, subject_id):
                return False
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
            stmt = pg_insert(t).values(rows)
            conn.execute(
                stmt.on_conflict_do_nothing(
                    index_elements=[t.c.subject_kind, t.c.subject_id, t.c.corpus_file_id],
                    index_where=t.c.corpus_file_id.isnot(None),
                )
            )
            return True

    def mark_unknown(self, subject_kind: str, subject_id: str) -> None:
        t = self._table
        stmt = pg_insert(t).values(subject_kind=subject_kind, subject_id=subject_id, record_kind=RECORD_UNKNOWN)
        stmt = stmt.on_conflict_do_update(
            index_elements=[t.c.subject_kind, t.c.subject_id],
            index_where=t.c.corpus_file_id.is_(None),
            set_={"record_kind": RECORD_UNKNOWN},
        )
        with self._engine.begin() as conn:
            conn.execute(stmt)

    def delete(self, subject_kind: str, subject_id: str) -> None:
        t = self._table
        with self._engine.begin() as conn:
            conn.execute(sa.delete(t).where(t.c.subject_kind == subject_kind, t.c.subject_id == subject_id))

    def _has_anchor(self, conn: sa.engine.Connection, subject_kind: str, subject_id: str) -> bool:
        t = self._table
        stmt = sa.select(sa.literal(1)).where(
            t.c.subject_kind == subject_kind, t.c.subject_id == subject_id, t.c.corpus_file_id.is_(None)
        )
        return conn.execute(stmt).first() is not None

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
