from __future__ import annotations

import secrets
from datetime import date
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.source_anchors import (
    ANCHOR_CREATED_BY,
    ANCHOR_FILE_TYPE,
    ANCHOR_ORIGIN,
    RecordEdge,
    SourceAnchorsDisabled,
    anchor_collection_id,
    anchor_page,
    kind_writable,
    refuse_memory_anchor,
    refuse_off_core_relationship,
    refuse_organisation_anchor,
    refuse_table_anchor,
    source_node_key,
    source_search_key,
)


_COLLECTION_ROLLUPS = (
    "node_alias_sources",
    "node_collection_membership",
    "node_collection_acl_membership",
    "edge_collection_membership",
    "node_collection_type_counts",
    "graph_collection_stats",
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
    ) -> dict[str, str]:
        corpus_id = anchor_collection_id(kind)
        if not kind_writable(kind):
            raise SourceAnchorsDisabled(kind)
        with self._engine.begin() as conn:
            return _ensure_anchor(conn, corpus_id, kind, source_id, name, source_hash)

    def delete_source_anchor(self, *, kind: str, source_id: str) -> bool:
        from src.repositories import graph_repo, resource_grants_repo

        corpus_id = anchor_collection_id(kind)
        with self._engine.begin() as conn:
            file_id = _anchor_file_id(conn, corpus_id, source_id)
            if file_id is None:
                return False
            conn.execute(sa.text("SELECT id FROM corpus_files WHERE id = :id FOR UPDATE"), {"id": file_id})
            _retire_old_names(conn, kind, corpus_id, file_id, keep=[source_node_key(kind, source_id)])
            graph_repo()._delete_file_evidence(conn, [file_id])
            conn.execute(sa.text("DELETE FROM corpus_files WHERE id = :id"), {"id": file_id})
        resource_grants_repo().delete_by_resource("corpus_file", file_id)
        return True

    def remove_kind(self, *, kind: str) -> dict[str, Any]:
        corpus_id = anchor_collection_id(kind)
        removed = sum(self.delete_source_anchor(kind=kind, source_id=s) for s in self.anchor_hashes(kind))
        with self._engine.begin() as conn:
            found = conn.execute(
                sa.text("SELECT id FROM file_corpora WHERE id = :id FOR UPDATE"), {"id": corpus_id}
            ).first()
            if found is None:
                return {"anchors_removed": removed, "collection_removed": False}
            for table in _COLLECTION_ROLLUPS:
                conn.execute(sa.text(f"DELETE FROM {table} WHERE corpus_id = :id"), {"id": corpus_id})
            conn.execute(sa.text("DELETE FROM file_corpora WHERE id = :id"), {"id": corpus_id})
        return {"anchors_removed": removed, "collection_removed": True}

    def ensure_source_node(self, *, kind: str, source_id: str, name: str, corpus_file_id: str) -> str:
        corpus_id = anchor_collection_id(kind)
        with self._engine.begin() as conn:
            return _ensure_node(conn, kind, corpus_id, source_id, name, corpus_file_id)

    def organisation_nodes_off_list(self, *, scope: Any, limit: int) -> list[dict[str, Any]]:
        scope.prepare_source_anchors()
        visible = scope.alias_visible("a", "FALSE")
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT a.fact_id, array_agg(a.natural_key ORDER BY a.natural_key) FILTER (WHERE {visible}) AS names "
                    "FROM node_aliases a WHERE a.type = 'organisation' GROUP BY a.fact_id "
                    f"HAVING NOT bool_or(starts_with(a.natural_key, :listed)) AND bool_or({visible}) "
                    "ORDER BY a.fact_id LIMIT :limit"
                ),
                {"listed": source_node_key("organisation", ""), "limit": limit, **visible.params},
            ).all()
        return [{"node_id": row.fact_id, "names": list(row.names)} for row in rows]

    def listed_organisation_nodes(self, row_ids: list[str]) -> dict[str, str]:
        keys = {source_node_key("organisation", row_id): row_id for row_id in row_ids}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT natural_key, fact_id FROM node_aliases WHERE type = 'organisation' "
                    "AND natural_key = ANY(:keys)"
                ),
                {"keys": list(keys)},
            ).all()
        return {keys[row.natural_key]: row.fact_id for row in rows}

    def anchor_hashes(self, kind: str) -> dict[str, str]:
        corpus_id = anchor_collection_id(kind)
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT source_stable_id, source_sha256 FROM corpus_file_sources WHERE corpus_id = :corpus_id"),
                {"corpus_id": corpus_id},
            ).all()
        return {row[0]: row[1] for row in rows}

    def write_record(
        self,
        *,
        kind: str,
        source_id: str,
        name: str,
        source_hash: str,
        document_date: date | None = None,
        edges: tuple[RecordEdge, ...] = (),
        quote: str | None = None,
    ) -> str:
        from src.repositories import graph_repo

        corpus_id = anchor_collection_id(kind)
        if not kind_writable(kind):
            raise SourceAnchorsDisabled(kind)
        for edge in edges:
            refuse_off_core_relationship(kind, edge.type, edge.dst_kind)
        graph = graph_repo()
        with self._engine.begin() as conn:
            anchor = _ensure_anchor(conn, corpus_id, kind, source_id, name, source_hash)
            file_id = anchor["corpus_file_id"]
            conn.execute(sa.text("SELECT id FROM corpus_files WHERE id = :id FOR UPDATE"), {"id": file_id})
            removed = conn.execute(
                sa.text("DELETE FROM claims WHERE corpus_file_id = :id RETURNING corpus_id, fact_id, edge_id"),
                {"id": file_id},
            )
            graph._decrement_collection_stats_for_deleted_claims(conn, removed.mappings().all())
            fact_id = _ensure_node(conn, kind, corpus_id, source_id, name, file_id)
            claim = {
                "corpus_file_id": file_id,
                "corpus_id": corpus_id,
                "file_sha256": source_hash,
                "quote": name,
                "document_date": document_date,
                "conn": conn,
            }
            graph.add_claim(fact_id=fact_id, **{**claim, "quote": name if quote is None else quote})
            for edge in edges:
                resolved = graph._resolve_alias(conn, source_node_key(edge.dst_kind, edge.dst_id), edge.dst_kind)
                if resolved["fact_id"] is None:
                    raise ValueError(resolved["error"])
                edge_id = graph.create_edge(src=fact_id, type=edge.type, dst=resolved["fact_id"], conn=conn)
                graph.add_claim(edge_id=edge_id, **claim)
        return fact_id


def _ensure_anchor(
    conn: Connection, corpus_id: str, kind: str, source_id: str, name: str, source_hash: str
) -> dict[str, str]:
    if not source_id or source_id.startswith("graph:"):
        raise ValueError(f"not a usable source id: {source_id!r}")
    if kind == "table":
        refuse_table_anchor(conn, source_id, name)
    if kind == "memory":
        refuse_memory_anchor(conn, source_id)
    if kind == "organisation":
        refuse_organisation_anchor(conn)
    source_url = anchor_page(kind, source_id)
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
        sa.text("UPDATE corpus_file_sources SET source_sha256 = :hash, source_url = :url WHERE corpus_file_id = :id"),
        {"id": file_id, "hash": source_hash, "url": source_url},
    )
    return {"corpus_file_id": file_id, "corpus_id": corpus_id, "sha256": source_hash}


def _ensure_node(conn: Connection, kind: str, corpus_id: str, source_id: str, name: str, corpus_file_id: str) -> str:
    from src.repositories import graph_repo

    graph = graph_repo()
    key = source_node_key(kind, source_id)
    resolved = graph._resolve_alias(conn, key, kind)
    fact_id = resolved["fact_id"]
    if fact_id is None:
        raise ValueError(resolved["error"])
    graph.add_alias_source(type=kind, natural_key=key, corpus_id=corpus_id, corpus_file_id=corpus_file_id, conn=conn)
    label = (
        name
        if _claim_alias(conn, kind, name, fact_id)
        else f"{name} [{_disambiguator(kind, source_id, corpus_file_id)}]"
    )
    if label != name:
        _claim_alias(conn, kind, label, fact_id)
    graph.add_alias_source(type=kind, natural_key=label, corpus_id=corpus_id, corpus_file_id=corpus_file_id, conn=conn)
    search_key = source_search_key(kind, label)
    if _claim_alias(conn, kind, search_key, fact_id):
        graph.add_alias_source(
            type=kind, natural_key=search_key, corpus_id=corpus_id, corpus_file_id=corpus_file_id, conn=conn
        )
    _retire_old_names(conn, kind, corpus_id, corpus_file_id, keep=[key, label, search_key])
    return fact_id


def _disambiguator(kind: str, source_id: str, corpus_file_id: str) -> str:
    return corpus_file_id.removeprefix("cf_") if kind == "organisation" else source_id


def _claim_alias(conn: Connection, kind: str, natural_key: str, fact_id: str) -> bool:
    conn.execute(
        sa.text(
            "INSERT INTO node_aliases (fact_id, type, natural_key) VALUES (:fid, :type, :nk) "
            "ON CONFLICT (type, natural_key) DO NOTHING"
        ),
        {"fid": fact_id, "type": kind, "nk": natural_key},
    )
    owner = conn.execute(
        sa.text("SELECT fact_id FROM node_aliases WHERE type = :type AND natural_key = :nk"),
        {"type": kind, "nk": natural_key},
    ).scalar()
    return owner == fact_id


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
