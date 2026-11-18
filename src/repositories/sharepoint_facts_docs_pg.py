from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Optional

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.repositories.sharepoint_state_pg import _decode

ROW_MODE_MARKER = "docs_in_rows"
_CHUNK = 1000

_UPSERT = sa.text(
    "INSERT INTO sharepoint_facts_docs (connection_id, doc_key, entry, updated_at) "
    "VALUES (:cid, :key, CAST(:entry AS jsonb), now()) "
    "ON CONFLICT (connection_id, doc_key) DO UPDATE SET entry = EXCLUDED.entry, updated_at = EXCLUDED.updated_at "
    "WHERE sharepoint_facts_docs.entry IS DISTINCT FROM EXCLUDED.entry"
)
_DELETE_KEYS = sa.text("DELETE FROM sharepoint_facts_docs WHERE connection_id = :cid AND doc_key = ANY(:keys)")
_DELETE_OTHERS = sa.text("DELETE FROM sharepoint_facts_docs WHERE connection_id = :cid AND NOT (doc_key = ANY(:keys))")
_INSERT_ROW_MODE_BLOB = sa.text(
    "INSERT INTO sharepoint_connection_state (connection_id, kind, payload, updated_at) "
    "VALUES (:cid, 'facts', CAST(:payload AS jsonb), now()) ON CONFLICT (connection_id, kind) DO NOTHING"
)
_UPSERT_BLOB = sa.text(
    "INSERT INTO sharepoint_connection_state (connection_id, kind, payload, updated_at) "
    "VALUES (:cid, 'facts', CAST(:payload AS jsonb), now()) "
    "ON CONFLICT (connection_id, kind) DO UPDATE SET payload = EXCLUDED.payload, updated_at = EXCLUDED.updated_at"
)


def read_docs(conn: Connection, connection_id: str) -> Dict[str, Any]:
    rows = conn.execute(
        sa.text("SELECT doc_key, entry FROM sharepoint_facts_docs WHERE connection_id = :cid"),
        {"cid": connection_id},
    )
    return {str(key): _decode(entry) for key, entry in rows}


def upsert_docs(conn: Connection, connection_id: str, entries: Dict[str, Any]) -> None:
    keys = sorted(entries)
    for chunk in _chunks(keys):
        conn.execute(
            _UPSERT,
            [{"cid": connection_id, "key": key, "entry": json.dumps(entries[key])} for key in chunk],
        )


def _chunks(items: List[Any]) -> Iterable[List[Any]]:
    for start in range(0, len(items), _CHUNK):
        yield items[start : start + _CHUNK]


class SharepointFactsDocsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get_all(self, connection_id: str) -> Dict[str, Any]:
        with self._engine.connect() as conn:
            return read_docs(conn, connection_id)

    def get_one(self, connection_id: str, doc_key: str) -> Optional[Dict[str, Any]]:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT entry FROM sharepoint_facts_docs WHERE connection_id = :cid AND doc_key = :key"),
                {"cid": connection_id, "key": doc_key},
            ).first()
        return _decode(row[0]) if row is not None else None

    def is_row_mode(self, connection_id: str) -> bool:
        with self._engine.connect() as conn:
            return self._mode(conn, connection_id, lock=False) == "rows"

    def ensure_row_mode(self, connection_id: str, *, convert: bool) -> bool:
        with self._engine.connect() as conn:
            state = self._mode(conn, connection_id, lock=False)
        if state != "legacy" or not convert:
            return state == "rows"
        with self._engine.begin() as conn:
            state = self._mode(conn, connection_id, lock=True)
            if state == "legacy":
                self._convert(conn, connection_id)
                return True
            return state == "rows"

    def put_split(
        self,
        connection_id: str,
        blob: Dict[str, Any],
        *,
        set_entries: Dict[str, Any],
        removed: Iterable[str],
        replace_all: bool,
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(_UPSERT_BLOB, {"cid": connection_id, "payload": json.dumps({**blob, ROW_MODE_MARKER: True})})
            self._write_rows(conn, connection_id, set_entries, removed)
            if replace_all:
                conn.execute(_DELETE_OTHERS, {"cid": connection_id, "keys": sorted(set_entries)})

    def merge(self, connection_id: str, *, set_entries: Dict[str, Any], removed: Iterable[str], convert: bool) -> bool:
        with self._engine.begin() as conn:
            state = self._mode(conn, connection_id, lock=True)
            if state == "absent" and convert:
                conn.execute(
                    _INSERT_ROW_MODE_BLOB,
                    {"cid": connection_id, "payload": json.dumps({"version": 1, ROW_MODE_MARKER: True})},
                )
                state = self._mode(conn, connection_id, lock=True)
            if state == "legacy" and convert:
                self._convert(conn, connection_id)
            elif state != "rows":
                return False
            self._write_rows(conn, connection_id, set_entries, removed)
            return True

    def delete(self, connection_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("DELETE FROM sharepoint_facts_docs WHERE connection_id = :cid"), {"cid": connection_id}
            )

    def _mode(self, conn: Connection, connection_id: str, *, lock: bool) -> str:
        row = conn.execute(
            sa.text(
                "SELECT payload ? :marker AS converted, payload ? 'docs' AS has_docs FROM sharepoint_connection_state "
                "WHERE connection_id = :cid AND kind = 'facts'" + (" FOR UPDATE" if lock else "")
            ),
            {"cid": connection_id, "marker": ROW_MODE_MARKER},
        ).first()
        if row is None:
            return "absent"
        if row.converted:
            return "rows"
        return "legacy" if row.has_docs else "absent"

    def _convert(self, conn: Connection, connection_id: str) -> None:
        conn.execute(sa.text("DELETE FROM sharepoint_facts_docs WHERE connection_id = :cid"), {"cid": connection_id})
        conn.execute(
            sa.text(
                "INSERT INTO sharepoint_facts_docs (connection_id, doc_key, entry, updated_at) "
                "SELECT s.connection_id, d.key, d.value, now() FROM sharepoint_connection_state s, "
                "jsonb_each(CASE WHEN jsonb_typeof(s.payload -> 'docs') = 'object' "
                "THEN s.payload -> 'docs' ELSE '{}'::jsonb END) d "
                "WHERE s.connection_id = :cid AND s.kind = 'facts' "
                "ON CONFLICT (connection_id, doc_key) DO NOTHING"
            ),
            {"cid": connection_id},
        )
        conn.execute(
            sa.text(
                "UPDATE sharepoint_connection_state "
                "SET payload = (payload - 'docs') || CAST(:marker AS jsonb), updated_at = now() "
                "WHERE connection_id = :cid AND kind = 'facts'"
            ),
            {"cid": connection_id, "marker": json.dumps({ROW_MODE_MARKER: True})},
        )

    def _write_rows(
        self, conn: Connection, connection_id: str, set_entries: Dict[str, Any], removed: Iterable[str]
    ) -> None:
        upsert_docs(conn, connection_id, set_entries)
        gone = sorted(set(removed) - set(set_entries))
        for chunk in _chunks(gone):
            conn.execute(_DELETE_KEYS, {"cid": connection_id, "keys": chunk})
