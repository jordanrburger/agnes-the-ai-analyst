from __future__ import annotations

import fnmatch
import json
import secrets
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src import graph_typed_values
from src.facts.merge_plan import evidence_collections
from src.repositories import graph_resolution_pg as graph_resolution
from src.repositories.graph_pg import (
    SubjectNotFound,
    _clear_all_corpus_graph_versions,
    _decode_jsonb,
    _parse_document_date,
)

PROPOSAL_EDGE_TYPE = "possible_duplicate_of"
NODE_SLOT = "node"

_CLAIM_COLUMNS = "corpus_file_id, corpus_id, file_sha256, attrs, quote, quote_hash, document_date, audience, created_at, document_status"


class MergeRefused(ValueError):
    def __init__(self, reason: str, message: str, **detail: Any) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message
        self.detail = detail


class MergeLogEntryNotFound(LookupError):
    pass


@dataclass
class _EdgeMove:
    row: dict[str, Any]
    survivor_id: str | None = None
    correction: dict[str, Any] | None = None


@dataclass
class _EdgeMoves:
    repoint: list[_EdgeMove] = field(default_factory=list)
    collapse: list[_EdgeMove] = field(default_factory=list)
    drop: list[_EdgeMove] = field(default_factory=list)


def _claim_content(row: Any) -> dict[str, Any]:
    return {
        "corpus_file_id": row["corpus_file_id"],
        "corpus_id": row["corpus_id"],
        "file_sha256": row["file_sha256"],
        "attrs": _decode_jsonb(row["attrs"]) or {},
        "quote": row["quote"],
        "quote_hash": row["quote_hash"],
        "document_date": row["document_date"].isoformat() if row["document_date"] else None,
        "audience": row["audience"],
        "created_at": row["created_at"].isoformat() if row["created_at"] else None,
        "document_status": row["document_status"],
    }


def _correction_rows(conn: Connection, kind: str, subject_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
    if not subject_ids:
        return {}
    rows = (
        conn.execute(
            sa.text(
                "SELECT subject_kind, subject_id, natural_keys, verdict, reason, decided_by, decided_at "
                "FROM corrections WHERE subject_kind = :kind AND subject_id = ANY(:ids)"
            ),
            {"kind": kind, "ids": list(subject_ids)},
        )
        .mappings()
        .all()
    )
    return {
        r["subject_id"]: {
            "subject_kind": r["subject_kind"],
            "natural_keys": _decode_jsonb(r["natural_keys"]),
            "verdict": r["verdict"],
            "reason": r["reason"],
            "decided_by": r["decided_by"],
            "decided_at": r["decided_at"].isoformat() if r["decided_at"] else None,
        }
        for r in rows
    }


def _delete_correction(conn: Connection, kind: str, subject_id: str) -> None:
    conn.execute(
        sa.text("DELETE FROM corrections WHERE subject_kind = :kind AND subject_id = :id"),
        {"kind": kind, "id": subject_id},
    )


def _restore_correction(conn: Connection, subject_id: str, correction: dict[str, Any]) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO corrections "
            "(subject_kind, subject_id, natural_keys, verdict, reason, decided_by, decided_at) "
            "VALUES (:kind, :id, CAST(:nk AS JSONB), :verdict, :reason, :by, CAST(:at AS TIMESTAMPTZ)) "
            "ON CONFLICT (subject_kind, subject_id) DO NOTHING"
        ),
        {
            "kind": correction["subject_kind"],
            "id": subject_id,
            "nk": json.dumps(correction["natural_keys"]),
            "verdict": correction["verdict"],
            "reason": correction["reason"],
            "by": correction["decided_by"],
            "at": correction["decided_at"],
        },
    )


def _absorb_claim_attrs(
    conn: Connection,
    column: str,
    from_id: str,
    to_id: str,
    *,
    keep_canonical_attr_values: bool,
    keep_canonical_attr_keys: frozenset[str] = frozenset(),
) -> tuple[list[dict[str, Any]], int]:
    pairs = (
        conn.execute(
            sa.text(
                "SELECT m.attrs AS theirs, s.id AS survivor, s.attrs AS ours FROM claims m "
                f"JOIN claims s ON s.{column} = :dst AND s.corpus_file_id = m.corpus_file_id "
                "AND s.quote_hash = m.quote_hash AND COALESCE(s.audience, '') = COALESCE(m.audience, '') "
                f"WHERE m.{column} = :src"
            ),
            {"src": from_id, "dst": to_id},
        )
        .mappings()
        .all()
    )
    additions: list[dict[str, Any]] = []
    dropped = 0
    conflicts: set[str] = set()
    for pair in pairs:
        theirs = _decode_jsonb(pair["theirs"]) or {}
        ours = _decode_jsonb(pair["ours"]) or {}
        differing = {key for key, value in theirs.items() if key in ours and ours[key] != value}
        conflicts |= differing
        dropped += len(differing)
        added = {key: value for key, value in theirs.items() if key not in ours}
        if added:
            conn.execute(
                sa.text("UPDATE claims SET attrs = attrs || CAST(:added AS JSONB) WHERE id = :id"),
                {"added": json.dumps(added), "id": pair["survivor"]},
            )
            graph_typed_values.refresh_claims(conn, [pair["survivor"]])
            additions.append({"claim_id": pair["survivor"], "keys": sorted(added)})
    blocking = conflicts - keep_canonical_attr_keys
    if blocking and not keep_canonical_attr_values:
        raise MergeRefused(
            "claim_attrs_conflict",
            f"The same quote gives different values for {sorted(blocking)} on {from_id} and {to_id}. Set "
            "keep_canonical_attr_values to keep the canonical's values; the others come back on undo.",
            attr_keys=sorted(blocking),
        )
    return additions, dropped


def _take_duplicate_claims(
    conn: Connection, column: str, from_id: str, to_id: str, *, only_ids: Sequence[str] | None = None
) -> list[dict[str, Any]]:
    rows = (
        conn.execute(
            sa.text(
                f"SELECT m.id, {_CLAIM_COLUMNS} FROM claims m WHERE m.{column} = :src AND EXISTS ("
                f"  SELECT 1 FROM claims c WHERE c.{column} = :dst "
                "    AND c.corpus_file_id = m.corpus_file_id AND c.quote_hash = m.quote_hash "
                "    AND COALESCE(c.audience, '') = COALESCE(m.audience, '')) "
                "AND (CAST(:only_ids AS TEXT[]) IS NULL OR m.id = ANY(CAST(:only_ids AS TEXT[])))"
            ),
            {"src": from_id, "dst": to_id, "only_ids": None if only_ids is None else list(only_ids)},
        )
        .mappings()
        .all()
    )
    if rows:
        conn.execute(sa.text("DELETE FROM claims WHERE id = ANY(:ids)"), {"ids": [r["id"] for r in rows]})
    return [_claim_content(r) for r in rows]


def _move_claims(conn: Connection, column: str, from_id: str, to_id: str) -> list[str]:
    return list(
        conn.execute(
            sa.text(f"UPDATE claims SET {column} = :dst WHERE {column} = :src RETURNING id"),
            {"src": from_id, "dst": to_id},
        )
        .scalars()
        .all()
    )


def _restore_claim(conn: Connection, *, fact_id: str | None, edge_id: str | None, claim: dict[str, Any]) -> bool:
    claim_id = "c_" + secrets.token_hex(8)
    result = conn.execute(
        sa.text(
            "INSERT INTO claims "
            "(id, fact_id, edge_id, corpus_file_id, corpus_id, file_sha256, attrs, quote, "
            " quote_hash, document_date, audience, created_at, document_status) "
            "SELECT :id, :fact_id, :edge_id, f.id, f.corpus_id, "
            "       CAST(:file_sha256 AS VARCHAR), CAST(:attrs AS JSONB), "
            "       :quote, :quote_hash, CAST(:document_date AS DATE), :audience, CAST(:created_at AS TIMESTAMPTZ), "
            "       CAST(:document_status AS TEXT) "
            "FROM corpus_files f WHERE f.id = :corpus_file_id "
            "AND f.sha256 IS NOT DISTINCT FROM CAST(:file_sha256 AS VARCHAR) "
            "ON CONFLICT DO NOTHING"
        ),
        {
            "id": claim_id,
            "fact_id": fact_id,
            "edge_id": edge_id,
            "corpus_file_id": claim["corpus_file_id"],
            "file_sha256": claim.get("file_sha256") or "",
            "attrs": json.dumps(claim.get("attrs") or {}),
            "quote": claim["quote"],
            "quote_hash": claim["quote_hash"],
            "document_date": _parse_document_date(claim.get("document_date")),
            "audience": claim.get("audience"),
            "created_at": claim.get("created_at"),
            "document_status": claim.get("document_status"),
        },
    )
    if result.rowcount:
        graph_typed_values.refresh_claims(conn, [claim_id])
    return bool(result.rowcount)


def _insert_edge(conn: Connection, *, src: str, type_: str, dst: str) -> str | None:
    edge_id = "e_" + secrets.token_hex(8)
    inserted = conn.execute(
        sa.text(
            "INSERT INTO edges (id, src, type, dst) "
            "SELECT :id, CAST(:src AS VARCHAR), :type, CAST(:dst AS VARCHAR) "
            "WHERE EXISTS (SELECT 1 FROM nodes WHERE id = CAST(:src AS VARCHAR)) "
            "AND EXISTS (SELECT 1 FROM nodes WHERE id = CAST(:dst AS VARCHAR)) "
            "ON CONFLICT (src, type, dst) DO NOTHING RETURNING id"
        ),
        {"id": edge_id, "src": src, "type": type_, "dst": dst},
    ).scalar()
    return inserted


def _first_alias(conn: Connection, node_id: str) -> str | None:
    return conn.execute(
        sa.text("SELECT natural_key FROM node_aliases WHERE fact_id = :id ORDER BY natural_key LIMIT 1"),
        {"id": node_id},
    ).scalar()


def _refresh_edge_correction_keys(conn: Connection, node_ids: Sequence[str]) -> None:
    rows = (
        conn.execute(
            sa.text(
                "SELECT e.id, e.src, e.type, e.dst FROM edges e "
                "JOIN corrections co ON co.subject_kind = 'edge' AND co.subject_id = e.id "
                "WHERE e.src = ANY(:ids) OR e.dst = ANY(:ids)"
            ),
            {"ids": list(node_ids)},
        )
        .mappings()
        .all()
    )
    for row in rows:
        keys = [_first_alias(conn, row["src"]), row["type"], _first_alias(conn, row["dst"])]
        conn.execute(
            sa.text(
                "UPDATE corrections SET natural_keys = CAST(:nk AS JSONB) "
                "WHERE subject_kind = 'edge' AND subject_id = :id"
            ),
            {"nk": json.dumps(keys), "id": row["id"]},
        )


def _affected_corpora(conn: Connection, node_id: str) -> list[str]:
    return list(
        conn.execute(
            sa.text(
                "SELECT corpus_id FROM claims WHERE fact_id = :id "
                "UNION SELECT c.corpus_id FROM claims c JOIN edges e ON e.id = c.edge_id "
                "WHERE e.src = :id OR e.dst = :id"
            ),
            {"id": node_id},
        )
        .scalars()
        .all()
    )


def _evidence_counts(conn: Connection, node_id: str, *, excluding_edges: Sequence[str] = ()) -> int:
    return int(
        conn.execute(
            sa.text(
                "SELECT (SELECT COUNT(*) FROM claims WHERE fact_id = :id) + "
                "(SELECT COUNT(*) FROM claims c JOIN edges e ON e.id = c.edge_id "
                " WHERE (e.src = :id OR e.dst = :id) AND NOT (e.id = ANY(CAST(:excluded AS TEXT[]))))"
            ),
            {"id": node_id, "excluded": list(excluding_edges)},
        ).scalar()
        or 0
    )


def _refuse_merging_away_a_listed_organisation(conn: Connection, merged_id: str) -> None:
    from src.source_anchors import source_node_key

    listed = conn.execute(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM node_aliases "
            "WHERE fact_id = :id AND type = 'organisation' AND starts_with(natural_key, :listed))"
        ),
        {"id": merged_id, "listed": source_node_key("organisation", "")},
    ).scalar()
    if listed:
        raise MergeRefused(
            "listed_organisation",
            f"Node {merged_id} is a row of the Entity List, and each row stays its own Organisation. Merge other "
            "Nodes into it, or correct the list.",
        )


def _check_node_corrections(
    canonical: dict[str, Any] | None, merged: dict[str, Any] | None, canonical_id: str, merged_id: str
) -> None:
    canonical_verdict = canonical["verdict"] if canonical else None
    merged_verdict = merged["verdict"] if merged else None
    if canonical_verdict != merged_verdict:
        raise MergeRefused(
            "corrections_differ",
            f"Nodes {canonical_id} and {merged_id} carry different corrections "
            f"({canonical_verdict!r} and {merged_verdict!r}). Merging would change what the correction governs; "
            "resolve the correction first.",
            canonical_verdict=canonical_verdict,
            merged_verdict=merged_verdict,
        )


def _classify_edges(conn: Connection, canonical_id: str, merged_id: str, *, drop_internal_edges: bool) -> _EdgeMoves:
    edges = (
        conn.execute(
            sa.text("SELECT id, src, type, dst FROM edges WHERE src = :id OR dst = :id ORDER BY id"),
            {"id": merged_id},
        )
        .mappings()
        .all()
    )
    corrections = _correction_rows(conn, "edge", [e["id"] for e in edges])
    moves = _EdgeMoves()
    blocked_types: set[str] = set()
    for edge in edges:
        row = dict(edge)
        new_src = canonical_id if row["src"] == merged_id else row["src"]
        new_dst = canonical_id if row["dst"] == merged_id else row["dst"]
        correction = corrections.get(row["id"])
        if new_src == canonical_id and new_dst == canonical_id:
            if row["type"] != PROPOSAL_EDGE_TYPE and not drop_internal_edges:
                blocked_types.add(row["type"])
            moves.drop.append(_EdgeMove(row, correction=correction))
            continue
        survivor = conn.execute(
            sa.text("SELECT id FROM edges WHERE src = :src AND type = :type AND dst = :dst"),
            {"src": new_src, "type": row["type"], "dst": new_dst},
        ).scalar()
        if survivor is None:
            moves.repoint.append(_EdgeMove(row, correction=correction))
            continue
        survivor_correction = _correction_rows(conn, "edge", [survivor]).get(survivor)
        ours = correction["verdict"] if correction else None
        theirs = survivor_correction["verdict"] if survivor_correction else None
        if ours != theirs:
            raise MergeRefused(
                "edge_corrections_differ",
                f"Edge {row['id']} would collapse into edge {survivor}, but they carry different corrections "
                f"({ours!r} and {theirs!r}). Resolve the correction first.",
                edge_id=row["id"],
                survivor_id=survivor,
            )
        moves.collapse.append(_EdgeMove(row, survivor_id=survivor, correction=correction))
    if blocked_types:
        raise MergeRefused(
            "edge_between_nodes",
            f"Nodes {canonical_id} and {merged_id} are linked by {sorted(blocked_types)}. A relationship between "
            "two nodes suggests they are different entities. Set drop_internal_edges to merge anyway; the "
            "relationship and its evidence then leave the graph and come back on undo.",
            edge_types=sorted(blocked_types),
        )
    return moves


class GraphMergePgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def _merge_in(
        self,
        conn: Connection,
        *,
        canonical_id: str,
        merged_id: str,
        merged_by: str,
        allow_disjoint: bool,
        drop_internal_edges: bool,
        keep_canonical_attr_values: bool = False,
        keep_canonical_attr_keys: frozenset[str] = frozenset(),
        respect_keep_apart: bool = False,
        require_nested_collections: bool = False,
    ) -> dict[str, Any]:
        if canonical_id == merged_id:
            raise MergeRefused("same_node", f"Node {canonical_id} cannot be merged into itself.")
        nodes = {
            r["id"]: r["type"]
            for r in conn.execute(
                sa.text("SELECT id, type FROM nodes WHERE id = ANY(:ids) ORDER BY id FOR UPDATE"),
                {"ids": [canonical_id, merged_id]},
            ).mappings()
        }
        if canonical_id not in nodes:
            raise SubjectNotFound(canonical_id)
        if merged_id not in nodes:
            raise SubjectNotFound(merged_id)
        if nodes[canonical_id] != nodes[merged_id]:
            raise MergeRefused(
                "type_mismatch",
                f"merge_nodes requires matching types, got {nodes[canonical_id]!r} vs {nodes[merged_id]!r}",
            )
        _refuse_merging_away_a_listed_organisation(conn, merged_id)

        collections = evidence_collections(conn, [canonical_id, merged_id])
        canonical_collections = collections.get(canonical_id, frozenset())
        merged_collections = collections.get(merged_id, frozenset())
        evidence_unknown = not canonical_collections or not merged_collections
        disjoint = not evidence_unknown and not (canonical_collections & merged_collections)
        if disjoint and not allow_disjoint:
            raise MergeRefused(
                "disjoint_evidence",
                f"Nodes {canonical_id} and {merged_id} have evidence in different collections, so a wrong merge "
                "would join data from different permission groups. Set allow_disjoint on this merge after review.",
            )
        if require_nested_collections and not (
            canonical_collections
            and merged_collections
            and (canonical_collections <= merged_collections or merged_collections <= canonical_collections)
        ):
            raise MergeRefused(
                "different_collection",
                f"Nodes {canonical_id} and {merged_id} no longer have evidence in nested collections.",
            )
        if respect_keep_apart:
            from src.repositories.graph_resolution_pg import aliases_of, kept_apart

            names = aliases_of(conn, [canonical_id, merged_id])
            if kept_apart(conn, nodes[canonical_id], names.get(canonical_id, []), names.get(merged_id, [])):
                raise MergeRefused(
                    "kept_apart", f"Names on {canonical_id} and {merged_id} were separated by a reviewer."
                )

        node_corrections = _correction_rows(conn, "fact", [canonical_id, merged_id])
        canonical_correction = node_corrections.get(canonical_id)
        merged_correction = node_corrections.get(merged_id)
        _check_node_corrections(canonical_correction, merged_correction, canonical_id, merged_id)

        moves = _classify_edges(conn, canonical_id, merged_id, drop_internal_edges=drop_internal_edges)
        dropped_ids = [m.row["id"] for m in moves.drop]
        if dropped_ids:
            kept = _evidence_counts(conn, canonical_id, excluding_edges=dropped_ids) + _evidence_counts(
                conn, merged_id, excluding_edges=dropped_ids
            )
            dropped_claims = conn.execute(
                sa.text("SELECT COUNT(*) FROM claims WHERE edge_id = ANY(:ids)"), {"ids": dropped_ids}
            ).scalar()
            if dropped_claims and not kept:
                raise MergeRefused(
                    "would_lose_all_evidence",
                    f"All evidence for nodes {canonical_id} and {merged_id} sits on the relationship between them; "
                    "dropping it would leave the merged node with none.",
                )

        corpus_ids = sorted(set(_affected_corpora(conn, merged_id)))
        aliases = list(
            conn.execute(
                sa.text("UPDATE node_aliases SET fact_id = :canonical WHERE fact_id = :merged RETURNING natural_key"),
                {"canonical": canonical_id, "merged": merged_id},
            )
            .scalars()
            .all()
        )
        attr_additions, attr_values_dropped = _absorb_claim_attrs(
            conn,
            "fact_id",
            merged_id,
            canonical_id,
            keep_canonical_attr_values=keep_canonical_attr_values,
            keep_canonical_attr_keys=keep_canonical_attr_keys,
        )
        duplicate_claims = _take_duplicate_claims(conn, "fact_id", merged_id, canonical_id)
        claim_ids = _move_claims(conn, "fact_id", merged_id, canonical_id)

        edges_dropped = []
        for move in moves.drop:
            rows = (
                conn.execute(
                    sa.text(f"SELECT {_CLAIM_COLUMNS} FROM claims WHERE edge_id = :id"), {"id": move.row["id"]}
                )
                .mappings()
                .all()
            )
            if move.correction:
                _delete_correction(conn, "edge", move.row["id"])
            conn.execute(sa.text("DELETE FROM edges WHERE id = :id"), {"id": move.row["id"]})
            edges_dropped.append(
                {**move.row, "claims": [_claim_content(r) for r in rows], "correction": move.correction}
            )

        edges_collapsed = []
        for move in moves.collapse:
            edge_additions, edge_dropped = _absorb_claim_attrs(
                conn,
                "edge_id",
                move.row["id"],
                move.survivor_id,
                keep_canonical_attr_values=keep_canonical_attr_values,
            )
            attr_additions.extend(edge_additions)
            attr_values_dropped += edge_dropped
            duplicates = _take_duplicate_claims(conn, "edge_id", move.row["id"], move.survivor_id)
            moved = _move_claims(conn, "edge_id", move.row["id"], move.survivor_id)
            if move.correction:
                _delete_correction(conn, "edge", move.row["id"])
            conn.execute(sa.text("DELETE FROM edges WHERE id = :id"), {"id": move.row["id"]})
            edges_collapsed.append(
                {
                    **move.row,
                    "survivor_id": move.survivor_id,
                    "claim_ids": moved,
                    "duplicate_claims": duplicates,
                    "correction": move.correction,
                }
            )

        for move in moves.repoint:
            conn.execute(
                sa.text(
                    "UPDATE edges SET "
                    "src = CASE WHEN src = :merged THEN :canonical ELSE src END, "
                    "dst = CASE WHEN dst = :merged THEN :canonical ELSE dst END "
                    "WHERE id = :id"
                ),
                {"merged": merged_id, "canonical": canonical_id, "id": move.row["id"]},
            )

        conn.execute(sa.text("DELETE FROM nodes WHERE id = :id"), {"id": merged_id})

        canonical_keys_before = canonical_correction["natural_keys"] if canonical_correction else None
        if merged_correction:
            _delete_correction(conn, "fact", merged_id)
            before = (canonical_keys_before or {}).get("aliases") or []
            added = (merged_correction["natural_keys"] or {}).get("aliases") or []
            conn.execute(
                sa.text(
                    "UPDATE corrections SET natural_keys = CAST(:nk AS JSONB) "
                    "WHERE subject_kind = 'fact' AND subject_id = :id"
                ),
                {"nk": json.dumps({"aliases": sorted({*before, *added, *aliases})}), "id": canonical_id},
            )
        _refresh_edge_correction_keys(conn, [canonical_id])

        snapshot = {
            "canonical_id": canonical_id,
            "merged_id": merged_id,
            "type": nodes[canonical_id],
            "corpus_ids": corpus_ids,
            "aliases": aliases,
            "claim_ids": claim_ids,
            "duplicate_claims": duplicate_claims,
            "edges_repointed": [m.row for m in moves.repoint],
            "edges_collapsed": edges_collapsed,
            "edges_dropped": edges_dropped,
            "attr_additions": attr_additions,
            "merged_correction": merged_correction,
            "canonical_natural_keys": canonical_keys_before,
            "corrections_touched": bool(
                merged_correction or any(m.correction for m in moves.repoint + moves.collapse + moves.drop)
            ),
        }
        counts = {
            "aliases_moved": len(aliases),
            "claims_moved": len(claim_ids),
            "claims_already_on_canonical": len(duplicate_claims),
            "edges_moved": len(moves.repoint),
            "edges_collapsed": len(moves.collapse),
            "edge_claims_moved": sum(len(e["claim_ids"]) for e in edges_collapsed),
            "edge_claims_already_on_canonical": sum(len(e["duplicate_claims"]) for e in edges_collapsed),
            "proposals_dropped": sum(1 for e in edges_dropped if e["type"] == PROPOSAL_EDGE_TYPE),
            "internal_edges_dropped": sum(1 for e in edges_dropped if e["type"] != PROPOSAL_EDGE_TYPE),
            "internal_edge_claims_dropped": sum(len(e["claims"]) for e in edges_dropped),
            "claim_attrs_added": sum(len(a["keys"]) for a in attr_additions),
            "claim_attr_values_dropped": attr_values_dropped,
            "disjoint_evidence": disjoint,
            "evidence_unknown": evidence_unknown,
        }
        snapshot["counts"] = counts
        snapshot["merge_id"] = self._write_log(
            conn,
            kind="merge",
            canonical_id=canonical_id,
            other_id=merged_id,
            node_type=nodes[canonical_id],
            snapshot=snapshot,
            counts=counts,
            applied_by=merged_by,
        )
        graph_resolution.record_merge_group(
            conn, nodes[canonical_id], snapshot["merge_id"], canonical_id, canonical_collections | merged_collections
        )
        return snapshot

    def _write_log(
        self,
        conn: Connection,
        *,
        kind: str,
        canonical_id: str,
        other_id: str,
        node_type: str,
        snapshot: dict[str, Any],
        counts: dict[str, Any],
        applied_by: str,
    ) -> str:
        merge_id = "gm_" + secrets.token_hex(8)
        stored = json.loads(json.dumps(snapshot))
        duplicates = stored.pop("duplicate_claims", [])
        stored["duplicate_claim_count"] = len(duplicates)
        retained: list[dict[str, Any]] = [{"slot": NODE_SLOT, "claim": claim} for claim in duplicates]
        for edge in stored.get("edges_collapsed", []):
            edge["duplicate_claim_count"] = len(edge["duplicate_claims"])
            retained.extend({"slot": f"collapsed:{edge['id']}", "claim": c} for c in edge.pop("duplicate_claims"))
        for edge in stored.get("edges_dropped", []):
            edge["claim_count"] = len(edge["claims"])
            retained.extend({"slot": f"dropped:{edge['id']}", "claim": c} for c in edge.pop("claims"))
        conn.execute(
            sa.text(
                "INSERT INTO graph_merge_log (id, kind, canonical_id, merged_id, node_type, snapshot, counts, applied_by) "
                "VALUES (:id, :kind, :canonical, :other, :type, CAST(:snapshot AS JSONB), CAST(:counts AS JSONB), :by)"
            ),
            {
                "id": merge_id,
                "kind": kind,
                "canonical": canonical_id,
                "other": other_id,
                "type": node_type,
                "snapshot": json.dumps(stored),
                "counts": json.dumps(counts),
                "by": applied_by,
            },
        )
        for row in retained:
            conn.execute(
                sa.text(
                    "INSERT INTO graph_merge_retained_claims (merge_id, corpus_file_id, slot, claim) "
                    "VALUES (:merge_id, :file_id, :slot, CAST(:claim AS JSONB))"
                ),
                {
                    "merge_id": merge_id,
                    "file_id": row["claim"]["corpus_file_id"],
                    "slot": row["slot"],
                    "claim": json.dumps(row["claim"]),
                },
            )
        return merge_id

    def _load_snapshot(self, conn: Connection, merge_id: str, stored: Any) -> dict[str, Any]:
        snapshot = _decode_jsonb(stored)
        rows = (
            conn.execute(
                sa.text("SELECT slot, claim FROM graph_merge_retained_claims WHERE merge_id = :id ORDER BY id"),
                {"id": merge_id},
            )
            .mappings()
            .all()
        )
        by_slot: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            by_slot.setdefault(row["slot"], []).append(_decode_jsonb(row["claim"]))
        snapshot["duplicate_claims"] = by_slot.get(NODE_SLOT, [])
        for edge in snapshot.get("edges_collapsed", []):
            edge["duplicate_claims"] = by_slot.get(f"collapsed:{edge['id']}", [])
        for edge in snapshot.get("edges_dropped", []):
            edge["claims"] = by_slot.get(f"dropped:{edge['id']}", [])
        return snapshot

    def _audit(self, *, user_id: str, action: str, resource: str, params: dict[str, Any]) -> None:
        from src.repositories import audit_repo

        audit_repo().log(user_id=user_id, action=action, resource=resource, params=params)

    def _mark_stats_rebuilt(self, merge_ids: Sequence[str]) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE graph_merge_log SET stats_rebuilt_at = now() WHERE id = ANY(:ids)"),
                {"ids": list(merge_ids)},
            )

    def rebuild_pending_stats(self) -> int:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT id, snapshot -> 'corpus_ids' AS corpus_ids FROM graph_merge_log "
                        "WHERE stats_rebuilt_at IS NULL ORDER BY seq"
                    )
                )
                .mappings()
                .all()
            )
        if not rows:
            return 0
        corpus_ids = sorted({c for r in rows for c in (_decode_jsonb(r["corpus_ids"]) or [])})
        if corpus_ids:
            from src.repositories import graph_repo

            graph_repo().rebuild_collection_stats(corpus_ids=corpus_ids)
        self._mark_stats_rebuilt([r["id"] for r in rows])
        return len(corpus_ids)

    def _after_merge_committed(self, snapshot: dict[str, Any], merged_by: str) -> None:
        if snapshot["corrections_touched"]:
            _clear_all_corpus_graph_versions()
        self._audit(
            user_id=merged_by,
            action="graph.merge",
            resource=f"fact/{snapshot['canonical_id']}",
            params={"merge_id": snapshot["merge_id"], "merged_id": snapshot["merged_id"], **snapshot["counts"]},
        )

    def merge_nodes(
        self,
        *,
        canonical_id: str,
        merged_id: str,
        merged_by: str,
        allow_disjoint: bool = True,
        drop_internal_edges: bool = False,
        keep_canonical_attr_values: bool = False,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            snapshot = self._merge_in(
                conn,
                canonical_id=canonical_id,
                merged_id=merged_id,
                merged_by=merged_by,
                allow_disjoint=allow_disjoint,
                drop_internal_edges=drop_internal_edges,
                keep_canonical_attr_values=keep_canonical_attr_values,
            )
        self.rebuild_pending_stats()
        self._after_merge_committed(snapshot, merged_by)
        return snapshot

    def _already_applied(self, conn: Connection, canonical_id: str, merged_id: str) -> str | None:
        return conn.execute(
            sa.text(
                "SELECT id FROM graph_merge_log WHERE kind = 'merge' AND canonical_id = :canonical "
                "AND merged_id = :merged AND undone_at IS NULL ORDER BY seq DESC LIMIT 1"
            ),
            {"canonical": canonical_id, "merged": merged_id},
        ).scalar()

    def _apply_one(self, conn: Connection, entry: dict[str, Any], *, applied_by: str) -> dict[str, Any]:
        canonical_id = entry["canonical_id"]
        merged_id = entry["merged_id"]
        result: dict[str, Any] = {"canonical_id": canonical_id, "merged_id": merged_id}
        existing = self._already_applied(conn, canonical_id, merged_id)
        if existing:
            return {**result, "status": "skipped", "reason": "already_applied", "merge_id": existing}
        snapshot = self._merge_in(
            conn,
            canonical_id=canonical_id,
            merged_id=merged_id,
            merged_by=applied_by,
            allow_disjoint=bool(entry.get("allow_disjoint")),
            drop_internal_edges=bool(entry.get("drop_internal_edges")),
            keep_canonical_attr_values=bool(entry.get("keep_canonical_attr_values")),
            keep_canonical_attr_keys=frozenset(entry.get("keep_canonical_attr_keys") or ()),
            respect_keep_apart=bool(entry.get("respect_keep_apart")),
            require_nested_collections=bool(entry.get("require_nested_collections")),
        )
        return {
            **result,
            "status": "merged",
            "merge_id": snapshot["merge_id"],
            "counts": snapshot["counts"],
            "_snapshot": snapshot,
        }

    @staticmethod
    def _refused(entry: dict[str, Any], exc: Exception) -> dict[str, Any]:
        base = {"canonical_id": entry["canonical_id"], "merged_id": entry["merged_id"], "status": "refused"}
        if isinstance(exc, SubjectNotFound):
            return {**base, "reason": "node_not_found", "message": f"Node {exc} no longer exists."}
        refused = exc if isinstance(exc, MergeRefused) else None
        return {
            **base,
            "reason": refused.reason if refused else "refused",
            "message": refused.message if refused else str(exc),
            **(refused.detail if refused else {}),
        }

    def apply_merges(
        self,
        entries: Sequence[dict[str, Any]],
        *,
        applied_by: str,
        dry_run: bool,
        stop_check: Callable[[], dict[str, str] | None] | None = None,
        rebuild_stats: bool = True,
    ) -> dict[str, Any]:
        stopped_by = None
        if dry_run:
            results = self._simulate(entries, applied_by)
        else:
            results, stopped_by = self._apply(entries, applied_by, stop_check, rebuild_stats)
        totals: dict[str, int] = {"merged": 0, "skipped": 0, "refused": 0}
        for row in results:
            totals[row["status"]] += 1
        return {
            "dry_run": dry_run,
            "results": results,
            "totals": totals,
            "stopped_by": stopped_by,
            "not_attempted": len(entries) - len(results),
        }

    def _simulate(self, entries: Sequence[dict[str, Any]], applied_by: str) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        with self._engine.connect() as conn:
            outer = conn.begin()
            try:
                for entry in entries:
                    try:
                        with conn.begin_nested():
                            row = self._apply_one(conn, entry, applied_by=applied_by)
                    except (MergeRefused, SubjectNotFound) as exc:
                        results.append(self._refused(entry, exc))
                        continue
                    if row.pop("_snapshot", None) is not None:
                        row.pop("merge_id", None)
                    results.append(row)
            finally:
                outer.rollback()
        return results

    def _apply(
        self,
        entries: Sequence[dict[str, Any]],
        applied_by: str,
        stop_check: Callable[[], dict[str, str] | None] | None,
        rebuild_stats: bool = True,
    ) -> tuple[list[dict[str, Any]], dict[str, str] | None]:
        results: list[dict[str, Any]] = []
        stopped_by = None
        try:
            for entry in entries:
                stopped_by = stop_check() if stop_check else None
                if stopped_by:
                    break
                try:
                    with self._engine.begin() as conn:
                        row = self._apply_one(conn, entry, applied_by=applied_by)
                except (MergeRefused, SubjectNotFound) as exc:
                    results.append(self._refused(entry, exc))
                    continue
                snapshot = row.pop("_snapshot", None)
                if snapshot is not None:
                    self._after_merge_committed(snapshot, applied_by)
                results.append(row)
        finally:
            if rebuild_stats:
                self.rebuild_pending_stats()
        return results, stopped_by

    def list_entries(self, *, limit: int, before_seq: int | None = None) -> dict[str, Any]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT id, seq, kind, canonical_id, merged_id, node_type, counts, "
                        "       snapshot -> 'aliases' AS aliases, applied_by, applied_at, undone_at, "
                        "       undone_by, restored_node_id "
                        "FROM graph_merge_log WHERE (CAST(:before AS BIGINT) IS NULL OR seq < :before) "
                        "ORDER BY seq DESC LIMIT :limit"
                    ),
                    {"before": before_seq, "limit": limit + 1},
                )
                .mappings()
                .all()
            )
        page = rows[:limit]
        return {
            "data": [
                {
                    "id": r["id"],
                    "kind": r["kind"],
                    "canonical_id": r["canonical_id"],
                    "merged_id": r["merged_id"],
                    "type": r["node_type"],
                    "aliases": _decode_jsonb(r["aliases"]) or [],
                    "counts": _decode_jsonb(r["counts"]) or {},
                    "applied_by": r["applied_by"],
                    "applied_at": r["applied_at"].isoformat() if r["applied_at"] else None,
                    "undone_at": r["undone_at"].isoformat() if r["undone_at"] else None,
                    "undone_by": r["undone_by"],
                    "restored_node_id": r["restored_node_id"],
                }
                for r in page
            ],
            "has_more": len(rows) > limit,
            "next_cursor": str(page[-1]["seq"]) if len(rows) > limit else None,
        }

    def _lock_entry(self, conn: Connection, merge_id: str) -> dict[str, Any]:
        row = (
            conn.execute(
                sa.text(
                    "SELECT id, seq, kind, canonical_id, merged_id, node_type, snapshot, undone_at "
                    "FROM graph_merge_log WHERE id = :id FOR UPDATE"
                ),
                {"id": merge_id},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise MergeLogEntryNotFound(merge_id)
        if row["undone_at"] is not None:
            raise MergeRefused("already_undone", f"{merge_id} has already been undone.")
        return dict(row)

    def _refuse_if_later_entry_touches(self, conn: Connection, entry: dict[str, Any], node_ids: Sequence[str]) -> None:
        later = (
            conn.execute(
                sa.text(
                    "SELECT id FROM graph_merge_log WHERE seq > :seq AND undone_at IS NULL "
                    "AND (canonical_id = ANY(:ids) OR merged_id = ANY(:ids)) ORDER BY seq DESC"
                ),
                {"seq": entry["seq"], "ids": list(node_ids)},
            )
            .scalars()
            .all()
        )
        if later:
            raise MergeRefused(
                "later_change_first",
                f"Undo {later[0]} first: it changed the same nodes after this one.",
                blocking_ids=list(later),
            )

    def undo(self, merge_id: str, *, undone_by: str) -> dict[str, Any]:
        with self._engine.begin() as conn:
            entry = self._lock_entry(conn, merge_id)
            snapshot = self._load_snapshot(conn, merge_id, entry["snapshot"])
            if entry["kind"] == "merge":
                result = self._undo_merge(conn, entry, snapshot)
                self._keep_undone_merge_apart(conn, entry, result, undone_by)
            else:
                result = self._undo_separation(conn, entry, snapshot)
                conn.execute(
                    sa.text("DELETE FROM graph_keep_apart WHERE merge_log_id = :id"), {"id": entry["id"]}
                )
            conn.execute(
                sa.text(
                    "UPDATE graph_merge_log SET undone_at = now(), undone_by = :by, restored_node_id = :restored, "
                    "stats_rebuilt_at = NULL WHERE id = :id"
                ),
                {"id": merge_id, "by": undone_by, "restored": result.get("restored_node_id")},
            )
        self.rebuild_pending_stats()
        if snapshot.get("corrections_touched"):
            _clear_all_corpus_graph_versions()
        self._audit(
            user_id=undone_by,
            action="graph.split",
            resource=f"fact/{entry['canonical_id']}",
            params={"merge_id": merge_id, "kind": entry["kind"], **result},
        )
        return {"id": merge_id, "kind": entry["kind"], **result}

    def _keep_undone_merge_apart(
        self, conn: Connection, entry: dict[str, Any], result: dict[str, Any], undone_by: str
    ) -> None:
        graph_resolution.drop_merge_group(conn, entry["id"])
        restored = result.get("restored_node_id")
        if not restored:
            return
        aliases = graph_resolution.aliases_of(conn, [restored, entry["canonical_id"]])
        graph_resolution.record_keep_apart(
            conn,
            entry["node_type"],
            aliases.get(restored, []),
            aliases.get(entry["canonical_id"], []),
            created_by=undone_by,
            merge_log_id=entry["id"],
        )

    def _undo_merge(self, conn: Connection, entry: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
        canonical_id = entry["canonical_id"]
        merged_id = entry["merged_id"]
        node_type = conn.execute(
            sa.text("SELECT type FROM nodes WHERE id = :id FOR UPDATE"), {"id": canonical_id}
        ).scalar()
        if node_type is None:
            raise SubjectNotFound(canonical_id)
        partners = {
            endpoint
            for key in ("edges_repointed", "edges_collapsed", "edges_dropped")
            for edge in snapshot.get(key, [])
            for endpoint in (edge["src"], edge["dst"])
        } - {merged_id}
        self._refuse_if_later_entry_touches(conn, entry, sorted({canonical_id, merged_id, *partners}))

        new_id = "f_" + secrets.token_hex(8)
        conn.execute(sa.text("INSERT INTO nodes (id, type) VALUES (:id, :type)"), {"id": new_id, "type": node_type})
        aliases = (
            conn.execute(
                sa.text(
                    "UPDATE node_aliases SET fact_id = :new "
                    "WHERE type = :type AND natural_key = ANY(:aliases) AND fact_id = :canonical RETURNING natural_key"
                ),
                {"new": new_id, "type": node_type, "aliases": snapshot.get("aliases") or [], "canonical": canonical_id},
            )
            .scalars()
            .all()
        )
        moved = (
            conn.execute(
                sa.text("UPDATE claims SET fact_id = :new WHERE id = ANY(:ids) AND fact_id = :canonical RETURNING id"),
                {"new": new_id, "ids": snapshot.get("claim_ids") or [], "canonical": canonical_id},
            )
            .scalars()
            .all()
        )
        for addition in snapshot.get("attr_additions", []):
            conn.execute(
                sa.text("UPDATE claims SET attrs = attrs - CAST(:keys AS TEXT[]) WHERE id = :id"),
                {"keys": addition["keys"], "id": addition["claim_id"]},
            )
            graph_typed_values.refresh_claims(conn, [addition["claim_id"]])
        recreated = sum(
            _restore_claim(conn, fact_id=new_id, edge_id=None, claim=claim)
            for claim in snapshot.get("duplicate_claims", [])
        )

        def mapped(node_id: str) -> str:
            return new_id if node_id == merged_id else node_id

        edges_restored = 0
        edges_gone = 0
        edge_claims_restored = 0
        edge_claims_gone = 0

        for edge in snapshot.get("edges_repointed", []):
            updated = conn.execute(
                sa.text(
                    "UPDATE edges SET "
                    "src = CASE WHEN :was_src THEN :new ELSE src END, "
                    "dst = CASE WHEN :was_dst THEN :new ELSE dst END "
                    "WHERE id = :id RETURNING id"
                ),
                {
                    "new": new_id,
                    "was_src": edge["src"] == merged_id,
                    "was_dst": edge["dst"] == merged_id,
                    "id": edge["id"],
                },
            ).scalar()
            if updated:
                edges_restored += 1
            else:
                edges_gone += 1

        for edge in snapshot.get("edges_collapsed", []):
            restored_edge = _insert_edge(conn, src=mapped(edge["src"]), type_=edge["type"], dst=mapped(edge["dst"]))
            expected = len(edge.get("claim_ids") or []) + edge["duplicate_claim_count"]
            if restored_edge is None:
                edges_gone += 1
                edge_claims_gone += expected
                continue
            back = (
                conn.execute(
                    sa.text(
                        "UPDATE claims SET edge_id = :new WHERE id = ANY(:ids) AND edge_id = :survivor RETURNING id"
                    ),
                    {"new": restored_edge, "ids": edge.get("claim_ids") or [], "survivor": edge["survivor_id"]},
                )
                .scalars()
                .all()
            )
            count = len(back) + sum(
                _restore_claim(conn, fact_id=None, edge_id=restored_edge, claim=claim)
                for claim in edge.get("duplicate_claims") or []
            )
            edge_claims_restored += count
            edge_claims_gone += expected - count
            if expected and not count:
                conn.execute(sa.text("DELETE FROM edges WHERE id = :id"), {"id": restored_edge})
                edges_gone += 1
                continue
            if edge.get("correction"):
                _restore_correction(conn, restored_edge, edge["correction"])
            edges_restored += 1

        for edge in snapshot.get("edges_dropped", []):
            restored_edge = _insert_edge(conn, src=mapped(edge["src"]), type_=edge["type"], dst=mapped(edge["dst"]))
            claims = edge.get("claims") or []
            expected = edge["claim_count"]
            if restored_edge is None:
                edges_gone += 1
                edge_claims_gone += expected
                continue
            count = sum(_restore_claim(conn, fact_id=None, edge_id=restored_edge, claim=claim) for claim in claims)
            edge_claims_restored += count
            edge_claims_gone += expected - count
            if expected and not count:
                conn.execute(sa.text("DELETE FROM edges WHERE id = :id"), {"id": restored_edge})
                edges_gone += 1
                continue
            if edge.get("correction"):
                _restore_correction(conn, restored_edge, edge["correction"])
            edges_restored += 1

        if snapshot.get("merged_correction"):
            _restore_correction(conn, new_id, snapshot["merged_correction"])
            conn.execute(
                sa.text(
                    "UPDATE corrections SET natural_keys = CAST(:nk AS JSONB) "
                    "WHERE subject_kind = 'fact' AND subject_id = :id"
                ),
                {"nk": json.dumps(snapshot.get("canonical_natural_keys")), "id": canonical_id},
            )
        _refresh_edge_correction_keys(conn, [canonical_id, new_id])

        expected_claims = len(snapshot.get("claim_ids") or []) + snapshot["duplicate_claim_count"]
        return {
            "restored_node_id": new_id,
            "aliases_restored": len(aliases),
            "claims_restored": len(moved) + recreated,
            "claims_gone": expected_claims - len(moved) - recreated,
            "edges_restored": edges_restored,
            "edges_gone": edges_gone,
            "edge_claims_restored": edge_claims_restored,
            "edge_claims_gone": edge_claims_gone,
        }

    def split_node(self, *, canonical_id: str, snapshot: dict[str, Any], split_by: str) -> str:
        if snapshot.get("canonical_id") != canonical_id:
            raise SubjectNotFound(canonical_id)
        return self.undo(snapshot["merge_id"], undone_by=split_by)["restored_node_id"]

    def separate(
        self,
        *,
        node_id: str,
        separated_by: str,
        aliases: Sequence[str],
        claim_ids: Sequence[str] | None = None,
        file_glob: str | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        if bool(claim_ids) == bool(file_glob):
            raise MergeRefused("one_selector", "Choose claims either by claim ids or by a file path glob.")
        if not aliases:
            raise MergeRefused("no_alias", "Choose at least one alias for the new node.")
        with self._engine.connect() as conn:
            transaction = conn.begin()
            try:
                result = self._separate_in(
                    conn,
                    node_id=node_id,
                    separated_by=separated_by,
                    aliases=aliases,
                    claim_ids=claim_ids,
                    file_glob=file_glob,
                )
            except BaseException:
                transaction.rollback()
                raise
            if dry_run:
                transaction.rollback()
                result.pop("id", None)
                result.pop("new_node_id", None)
                return {**result, "dry_run": True}
            transaction.commit()
        self.rebuild_pending_stats()
        self._audit(
            user_id=separated_by,
            action="graph.node.separate",
            resource=f"fact/{node_id}",
            params={k: v for k, v in result.items() if k != "edge_claim_ids_left"},
        )
        return {**result, "dry_run": False}

    def _separate_in(
        self,
        conn: Connection,
        *,
        node_id: str,
        separated_by: str,
        aliases: Sequence[str],
        claim_ids: Sequence[str] | None,
        file_glob: str | None,
    ) -> dict[str, Any]:
        node_type = conn.execute(sa.text("SELECT type FROM nodes WHERE id = :id FOR UPDATE"), {"id": node_id}).scalar()
        if node_type is None:
            raise SubjectNotFound(node_id)
        if _correction_rows(conn, "fact", [node_id]):
            raise MergeRefused(
                "node_has_correction",
                f"Node {node_id} carries a correction; moving evidence off it would escape that correction.",
            )
        current_aliases = set(
            conn.execute(sa.text("SELECT natural_key FROM node_aliases WHERE fact_id = :id"), {"id": node_id})
            .scalars()
            .all()
        )
        unknown_aliases = sorted(set(aliases) - current_aliases)
        if unknown_aliases:
            raise MergeRefused(
                "unknown_alias", f"Aliases {unknown_aliases} are not on node {node_id}.", aliases=unknown_aliases
            )
        if not current_aliases - set(aliases):
            raise MergeRefused("would_strip_aliases", f"Node {node_id} must keep at least one alias.")

        rows = (
            conn.execute(
                sa.text(
                    "SELECT c.id, c.fact_id, c.edge_id, c.corpus_id, f.path, f.filename FROM claims c "
                    "JOIN corpus_files f ON f.id = c.corpus_file_id "
                    "LEFT JOIN edges e ON e.id = c.edge_id "
                    "WHERE c.fact_id = :id OR e.src = :id OR e.dst = :id"
                ),
                {"id": node_id},
            )
            .mappings()
            .all()
        )
        if claim_ids:
            wanted = set(claim_ids)
            selected = [r for r in rows if r["id"] in wanted]
            unknown_claims = sorted(wanted - {r["id"] for r in selected})
            if unknown_claims:
                raise MergeRefused(
                    "unknown_claim", f"Claims {unknown_claims} are not on node {node_id}.", claim_ids=unknown_claims
                )
        else:
            pattern = file_glob or ""
            selected = [
                r
                for r in rows
                if fnmatch.fnmatchcase(r["path"] or "", pattern) or fnmatch.fnmatchcase(r["filename"] or "", pattern)
            ]
        to_move = [r for r in selected if r["fact_id"] == node_id]
        edge_claims_left = [r["id"] for r in selected if r["edge_id"] is not None]
        if not to_move:
            raise MergeRefused(
                "nothing_selected",
                "No claims on the node itself match; claims on its edges stay on the original.",
                edge_claims_left=len(edge_claims_left),
            )
        if len(rows) == len(to_move):
            raise MergeRefused(
                "would_empty_node", f"Node {node_id} would have no evidence left, so it would be swept away."
            )

        new_id = "f_" + secrets.token_hex(8)
        conn.execute(sa.text("INSERT INTO nodes (id, type) VALUES (:id, :type)"), {"id": new_id, "type": node_type})
        conn.execute(
            sa.text("UPDATE node_aliases SET fact_id = :new WHERE fact_id = :id AND natural_key = ANY(:aliases)"),
            {"new": new_id, "id": node_id, "aliases": list(aliases)},
        )
        moved_ids = [r["id"] for r in to_move]
        conn.execute(
            sa.text("UPDATE claims SET fact_id = :new WHERE id = ANY(:ids)"), {"new": new_id, "ids": moved_ids}
        )
        corpus_ids = sorted({r["corpus_id"] for r in to_move})
        counts = {
            "aliases_moved": len(aliases),
            "claims_moved": len(moved_ids),
            "edge_claims_left": len(edge_claims_left),
        }
        snapshot = {
            "canonical_id": node_id,
            "merged_id": new_id,
            "type": node_type,
            "corpus_ids": corpus_ids,
            "aliases": sorted(aliases),
            "claim_ids": moved_ids,
            "counts": counts,
        }
        log_id = self._write_log(
            conn,
            kind="separate",
            canonical_id=node_id,
            other_id=new_id,
            node_type=node_type,
            snapshot=snapshot,
            counts=counts,
            applied_by=separated_by,
        )
        remaining = graph_resolution.aliases_of(conn, [node_id]).get(node_id, [])
        graph_resolution.record_keep_apart(
            conn, node_type, aliases, remaining, created_by=separated_by, merge_log_id=log_id
        )
        return {
            "id": log_id,
            "node_id": node_id,
            "new_node_id": new_id,
            **counts,
            "edge_claim_ids_left": edge_claims_left,
        }

    def _undo_separation(self, conn: Connection, entry: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
        node_id = entry["canonical_id"]
        new_id = entry["merged_id"]
        locked = set(
            conn.execute(
                sa.text("SELECT id FROM nodes WHERE id = ANY(:ids) ORDER BY id FOR UPDATE"),
                {"ids": [node_id, new_id]},
            )
            .scalars()
            .all()
        )
        if node_id not in locked:
            raise SubjectNotFound(node_id)
        self._refuse_if_later_entry_touches(conn, entry, [node_id, new_id])
        aliases = (
            conn.execute(
                sa.text(
                    "UPDATE node_aliases SET fact_id = :node WHERE fact_id = :new "
                    "AND natural_key = ANY(:aliases) RETURNING natural_key"
                ),
                {"node": node_id, "new": new_id, "aliases": snapshot.get("aliases") or []},
            )
            .scalars()
            .all()
        )
        duplicates = _take_duplicate_claims(
            conn, "fact_id", new_id, node_id, only_ids=snapshot.get("claim_ids") or []
        )
        moved = (
            conn.execute(
                sa.text("UPDATE claims SET fact_id = :node WHERE fact_id = :new AND id = ANY(:ids) RETURNING id"),
                {"node": node_id, "new": new_id, "ids": snapshot.get("claim_ids") or []},
            )
            .scalars()
            .all()
        )
        removed_now = (
            conn.execute(
                sa.text(
                    "DELETE FROM nodes WHERE id = :new "
                    "AND NOT EXISTS (SELECT 1 FROM claims WHERE fact_id = :new) "
                    "AND NOT EXISTS (SELECT 1 FROM node_aliases WHERE fact_id = :new) "
                    "AND NOT EXISTS (SELECT 1 FROM edges WHERE src = :new OR dst = :new) RETURNING id"
                ),
                {"new": new_id},
            ).scalar()
            is not None
        )
        return {
            "restored_node_id": None,
            "aliases_restored": len(aliases),
            "claims_restored": len(moved) + len(duplicates),
            "claims_gone": len(snapshot.get("claim_ids") or []) - len(moved) - len(duplicates),
            "new_node_removed": removed_now or new_id not in locked,
        }
