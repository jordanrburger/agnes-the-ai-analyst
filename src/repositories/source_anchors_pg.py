from __future__ import annotations

import secrets
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.source_anchors import (
    ANCHOR_CREATED_BY,
    ANCHOR_FILE_TYPE,
    ANCHOR_ORIGIN,
    SourceAnchorsDisabled,
    anchor_collection_id,
    anchors_enabled,
    source_node_key,
)


class SourceAnchorsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def ensure_source_anchor(
        self,
        *,
        kind: str,
        source_id: str,
        name: str,
        source_hash: str,
        source_url: str | None = None,
    ) -> dict[str, str]:
        corpus_id = anchor_collection_id(kind)
        if not anchors_enabled():
            raise SourceAnchorsDisabled(kind)
        if not source_id or source_id.startswith("graph:"):
            raise ValueError(f"not a usable source id: {source_id!r}")
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO file_corpora (id, slug, name, description, created_by, origin) "
                    "VALUES (:id, :id, :id, NULL, :created_by, :origin) ON CONFLICT (id) DO NOTHING"
                ),
                {"id": corpus_id, "created_by": ANCHOR_CREATED_BY, "origin": ANCHOR_ORIGIN},
            )
            file_id = _anchor_file_id(conn, corpus_id, source_id)
            if file_id is None:
                file_id = _insert_anchor_file(conn, corpus_id, source_id, name, source_hash, source_url)
            conn.execute(
                sa.text(
                    "UPDATE corpus_files SET filename = :name, sha256 = :hash, updated_at = now() "
                    "WHERE id = :id AND (filename <> :name OR sha256 <> :hash)"
                ),
                {"id": file_id, "name": name, "hash": source_hash},
            )
            conn.execute(
                sa.text(
                    "UPDATE corpus_file_sources SET source_sha256 = :hash, source_url = :url "
                    "WHERE corpus_file_id = :id"
                ),
                {"id": file_id, "hash": source_hash, "url": source_url},
            )
        return {"corpus_file_id": file_id, "corpus_id": corpus_id, "sha256": source_hash}

    def delete_source_anchor(self, *, kind: str, source_id: str) -> bool:
        from src.repositories import graph_repo

        corpus_id = anchor_collection_id(kind)
        with self._engine.begin() as conn:
            file_id = _anchor_file_id(conn, corpus_id, source_id)
            if file_id is None:
                return False
            conn.execute(sa.text("SELECT id FROM corpus_files WHERE id = :id FOR UPDATE"), {"id": file_id})
            graph_repo()._delete_file_evidence(conn, [file_id])
            conn.execute(sa.text("DELETE FROM corpus_files WHERE id = :id"), {"id": file_id})
        return True

    def ensure_source_node(self, *, kind: str, source_id: str, name: str, corpus_file_id: str) -> str:
        from src.repositories import graph_repo

        graph = graph_repo()
        corpus_id = anchor_collection_id(kind)
        key = source_node_key(kind, source_id)
        with self._engine.begin() as conn:
            resolved = graph._resolve_alias(conn, key, kind)
            fact_id = resolved["fact_id"]
            if fact_id is None:
                raise ValueError(resolved["error"])
            graph.add_alias_source(
                type=kind, natural_key=key, corpus_id=corpus_id, corpus_file_id=corpus_file_id, conn=conn
            )
            _retire_old_names(conn, kind, corpus_id, corpus_file_id, keep=[key, name])
            conn.execute(
                sa.text(
                    "INSERT INTO node_aliases (fact_id, type, natural_key) VALUES (:fid, :type, :nk) "
                    "ON CONFLICT (type, natural_key) DO NOTHING"
                ),
                {"fid": fact_id, "type": kind, "nk": name},
            )
            owner = conn.execute(
                sa.text("SELECT fact_id FROM node_aliases WHERE type = :type AND natural_key = :nk"),
                {"type": kind, "nk": name},
            ).scalar()
            if owner == fact_id:
                graph.add_alias_source(
                    type=kind, natural_key=name, corpus_id=corpus_id, corpus_file_id=corpus_file_id, conn=conn
                )
        return fact_id


def _anchor_file_id(conn: Connection, corpus_id: str, source_id: str) -> Any:
    return conn.execute(
        sa.text(
            "SELECT corpus_file_id FROM corpus_file_sources "
            "WHERE corpus_id = :corpus_id AND source_stable_id = :source_id"
        ),
        {"corpus_id": corpus_id, "source_id": source_id},
    ).scalar()


def _insert_anchor_file(
    conn: Connection,
    corpus_id: str,
    source_id: str,
    name: str,
    source_hash: str,
    source_url: str | None,
) -> str:
    file_id = "cf_" + secrets.token_hex(8)
    conn.execute(
        sa.text(
            "INSERT INTO corpus_files (id, corpus_id, filename, sha256, file_type, size_bytes, processing_status) "
            "VALUES (:id, :corpus_id, :name, :hash, :file_type, 0, 'indexed')"
        ),
        {"id": file_id, "corpus_id": corpus_id, "name": name, "hash": source_hash, "file_type": ANCHOR_FILE_TYPE},
    )
    inserted = conn.execute(
        sa.text(
            "INSERT INTO corpus_file_sources (corpus_file_id, corpus_id, source_stable_id, source_sha256, source_url) "
            "VALUES (:id, :corpus_id, :source_id, :hash, :url) "
            "ON CONFLICT (corpus_id, source_stable_id) DO NOTHING"
        ),
        {"id": file_id, "corpus_id": corpus_id, "source_id": source_id, "hash": source_hash, "url": source_url},
    ).rowcount
    if inserted:
        return file_id
    conn.execute(sa.text("DELETE FROM corpus_files WHERE id = :id"), {"id": file_id})
    winner = _anchor_file_id(conn, corpus_id, source_id)
    assert winner is not None
    return winner


def _retire_old_names(conn: Connection, kind: str, corpus_id: str, corpus_file_id: str, *, keep: list[str]) -> None:
    old = (
        conn.execute(
            sa.text(
                "DELETE FROM node_alias_file_sources "
                "WHERE corpus_file_id = :file_id AND type = :type AND NOT (natural_key = ANY(:keep)) "
                "RETURNING natural_key"
            ),
            {"file_id": corpus_file_id, "type": kind, "keep": keep},
        )
        .scalars()
        .all()
    )
    if not old:
        return
    conn.execute(
        sa.text(
            "DELETE FROM node_alias_sources WHERE type = :type AND corpus_id = :corpus_id "
            "AND natural_key = ANY(:old) AND NOT EXISTS (SELECT 1 FROM node_alias_file_sources f "
            "WHERE f.type = node_alias_sources.type AND f.natural_key = node_alias_sources.natural_key)"
        ),
        {"type": kind, "corpus_id": corpus_id, "old": list(old)},
    )
    conn.execute(
        sa.text(
            "DELETE FROM node_aliases a WHERE a.type = :type AND a.natural_key = ANY(:old) "
            "AND NOT EXISTS (SELECT 1 FROM node_alias_sources s WHERE s.type = a.type AND s.natural_key = a.natural_key)"
        ),
        {"type": kind, "old": list(old)},
    )
