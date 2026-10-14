from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection, Engine

from src.models.sharepoint_access import SpContentDependency

RECORD_LEGACY = "legacy"
RECORD_NONE = "none"
RECORD_FILE = "file"
RECORD_UNKNOWN = "unknown"


_OPEN_CHAT_TURN = sa.text(
    "WITH verdict AS ("
    " SELECT count(*) FILTER (WHERE record_kind IN ('none', 'legacy')) = cardinality(CAST(:subjects AS text[]))"
    " AND count(*) FILTER (WHERE record_kind NOT IN ('none', 'legacy')) = 0 AS known"
    " FROM sp_content_dependencies WHERE subject_kind = 'chat_delivery'"
    " AND subject_id = ANY(CAST(:subjects AS text[])) AND corpus_file_id IS NULL"
    "), anchor AS ("
    " INSERT INTO sp_content_dependencies (subject_kind, subject_id, record_kind)"
    " SELECT 'chat_turn', :turn, CASE WHEN known THEN 'none' ELSE 'unknown' END FROM verdict"
    " ON CONFLICT (subject_kind, subject_id) WHERE corpus_file_id IS NULL"
    " DO UPDATE SET record_kind = 'unknown' WHERE EXCLUDED.record_kind = 'unknown'"
    " RETURNING 1"
    "), copied AS ("
    " INSERT INTO sp_content_dependencies (subject_kind, subject_id, record_kind, corpus_file_id, sha256)"
    " SELECT DISTINCT target.kind, target.subject, 'file', d.corpus_file_id, d.sha256"
    " FROM sp_content_dependencies d"
    " CROSS JOIN (VALUES ('chat_turn', CAST(:turn AS text)), ('chat_delivery', CAST(:session AS text)))"
    " AS target(kind, subject)"
    " CROSS JOIN verdict"
    " WHERE verdict.known AND d.subject_kind = 'chat_delivery'"
    " AND d.subject_id = ANY(CAST(:subjects AS text[])) AND d.record_kind = 'file'"
    " ON CONFLICT (subject_kind, subject_id, corpus_file_id) WHERE corpus_file_id IS NOT NULL DO NOTHING"
    " RETURNING 1"
    ") SELECT known FROM verdict"
)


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
        self,
        subject_kind: str,
        subject_id: str,
        files: Sequence[tuple[str, str]],
        conn: Connection | None = None,
        *,
        anchor: bool = False,
    ) -> None:
        t = self._table
        with self._write(conn) as conn:
            conn.execute(sa.delete(t).where(t.c.subject_kind == subject_kind, t.c.subject_id == subject_id))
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
            if anchor or not files:
                rows.append(
                    {
                        "subject_kind": subject_kind,
                        "subject_id": subject_id,
                        "record_kind": RECORD_NONE,
                        "corpus_file_id": None,
                        "sha256": None,
                    }
                )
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

    def open_chat_turn(self, turn_id: str, session_subject: str, user_subject: str | None) -> bool:
        subjects = [session_subject] + ([user_subject] if user_subject else [])
        with self._engine.begin() as conn:
            known = conn.execute(_OPEN_CHAT_TURN, {"turn": turn_id, "session": session_subject, "subjects": subjects})
            return bool(known.scalar())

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
