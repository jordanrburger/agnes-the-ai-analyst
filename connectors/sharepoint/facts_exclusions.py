from __future__ import annotations

import fnmatch
from collections.abc import Iterable, Iterator, Sequence
from typing import Any

import sqlalchemy as sa

MAX_EXCLUDE_PATTERNS = 200
MAX_EXCLUDE_PATTERN_CHARS = 512
COUNT_BATCH_FILES = 5000


def collection_ids_for(connection: dict[str, Any]) -> list[str]:
    """The collections this connection's confirmed scopes route into.

    Same definition ``connectors.sharepoint.crawler._confirmed_scopes``
    uses — a scope with no ``collection_id`` has nowhere to put documents,
    so it has no documents to extract from either.
    """
    scopes = (connection.get("config") or {}).get("scopes")
    if not isinstance(scopes, list):
        return []
    out: list[str] = []
    for scope in scopes:
        if isinstance(scope, dict) and scope.get("source_scope_id") and scope.get("collection_id"):
            collection_id = str(scope["collection_id"])
            if collection_id not in out:
                out.append(collection_id)
    return out


def exclude_paths_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("facts_exclude_paths"))


def normalize_exclude_paths(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        raise ValueError("exclude_paths must be a list of glob strings")
    out: list[str] = []
    seen: set = set()
    for item in raw:
        if not isinstance(item, str):
            raise ValueError("exclude_paths entries must be strings")
        pattern = item.strip()
        if not pattern:
            continue
        if len(pattern) > MAX_EXCLUDE_PATTERN_CHARS:
            raise ValueError(f"an exclude_paths entry is longer than {MAX_EXCLUDE_PATTERN_CHARS} characters")
        if pattern.lower() in seen:
            continue
        seen.add(pattern.lower())
        out.append(pattern)
    if len(out) > MAX_EXCLUDE_PATTERNS:
        raise ValueError(f"exclude_paths holds at most {MAX_EXCLUDE_PATTERNS} patterns")
    return out


def stored_exclude_paths(connection: dict[str, Any] | None) -> list[str]:
    raw = ((((connection or {}).get("config") or {}).get("extraction") or {}).get("facts") or {}).get("exclude_paths")
    if not isinstance(raw, list):
        return []
    return [p for p in raw if isinstance(p, str) and p.strip()]


def resolve_exclude_paths(connection: dict[str, Any] | None) -> list[str]:
    if not connection or not exclude_paths_enabled():
        return []
    return [p.strip().lower() for p in stored_exclude_paths(connection)]


def path_is_excluded(path: str | None, patterns: Sequence[str]) -> bool:
    if not path or not patterns:
        return False
    lowered = path.lower()
    return any(fnmatch.fnmatchcase(lowered, pattern) for pattern in patterns)


def included_files(
    rows: Iterable[dict[str, Any]],
    connection: dict[str, Any],
    report: Any,
    partition: tuple[int, int] | None = None,
) -> Iterator[dict[str, Any]]:
    from connectors.sharepoint.facts_extraction import _partition_of

    patterns = resolve_exclude_paths(connection)
    for row in rows:
        if patterns and path_is_excluded(row.get("path"), patterns):
            if partition is None or partition[1] <= 1 or _partition_of(str(row["id"]), partition[1]) == partition[0]:
                report.docs_skipped_excluded += 1
            continue
        yield row


def excluded_file_ids(connection: dict[str, Any], patterns: Sequence[str]) -> list[str]:
    from src.repositories import corpus_files_repo

    files_repo = corpus_files_repo()
    return [
        str(row["id"])
        for collection_id in collection_ids_for(connection)
        for row in files_repo.list_for_corpus(collection_id)
        if path_is_excluded(row.get("path"), patterns)
    ]


def claim_counts(file_ids: list[str]) -> dict[str, int]:
    from src.repositories import graph_repo

    graph = graph_repo()
    out: dict[str, int] = {}
    for start in range(0, len(file_ids), COUNT_BATCH_FILES):
        out.update(graph.claims_count_by_file(file_ids[start : start + COUNT_BATCH_FILES]))
    return out


_ORPHAN_EDGES = (
    "SELECT e.id FROM edges e WHERE e.type <> 'possible_duplicate_of' "
    "AND NOT EXISTS (SELECT 1 FROM claims c WHERE c.edge_id = e.id) LIMIT :limit"
)
_ORPHAN_NODES = (
    "SELECT f.id FROM nodes f WHERE NOT EXISTS (SELECT 1 FROM claims c WHERE c.fact_id = f.id) "
    "AND NOT EXISTS (SELECT 1 FROM edges e WHERE (e.src = f.id OR e.dst = f.id) "
    "AND e.type <> 'possible_duplicate_of') "
    "AND (f.created_at IS NULL OR f.created_at <= now() - make_interval(secs => :grace_seconds)) LIMIT :limit"
)


def sweep_orphans_chunk(*, limit: int, grace_seconds: int | None = None) -> dict[str, Any]:
    from src.db_pg import get_engine
    from src.repositories.graph_pg import _ORPHAN_SWEEP_GRACE_S, _SWEEP_LOCK_ID

    grace = _ORPHAN_SWEEP_GRACE_S if grace_seconds is None else grace_seconds
    with get_engine().begin() as conn:
        if not conn.execute(sa.text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": _SWEEP_LOCK_ID}).scalar():
            return {"edges_deleted": 0, "nodes_deleted": 0, "skipped": True}
        edges = conn.execute(
            sa.text(f"DELETE FROM edges WHERE id IN ({_ORPHAN_EDGES}) RETURNING id"), {"limit": limit}
        ).all()
        nodes: Sequence[Any] = []
        if limit > len(edges):
            nodes = conn.execute(
                sa.text(f"DELETE FROM nodes WHERE id IN ({_ORPHAN_NODES}) RETURNING id"),
                {"limit": limit - len(edges), "grace_seconds": grace},
            ).all()
    return {"edges_deleted": len(edges), "nodes_deleted": len(nodes), "skipped": False}


def prune_excluded_evidence(
    connection: dict[str, Any], *, dry_run: bool, max_files: int, sweep_limit: int
) -> dict[str, Any]:
    from src.repositories import graph_repo

    patterns = resolve_exclude_paths(connection)
    excluded = excluded_file_ids(connection, patterns)
    counts = claim_counts(excluded)
    summary: dict[str, Any] = {
        "connection_id": connection.get("id"),
        "dry_run": dry_run,
        "patterns": len(patterns),
        "files_excluded": len(excluded),
        "files_with_claims": len(counts),
        "claims": sum(counts.values()),
    }
    if dry_run:
        return summary
    graph = graph_repo()
    batch = sorted(counts)[:max_files]
    claims_deleted = sum(graph.delete_claims_for_file(file_id) for file_id in batch)
    remaining = len(counts) - len(batch)
    sweep: dict[str, Any] = {"edges_deleted": 0, "nodes_deleted": 0, "skipped": False}
    if remaining == 0:
        sweep = sweep_orphans_chunk(limit=sweep_limit)
    swept = sweep["edges_deleted"] + sweep["nodes_deleted"]
    summary.update(
        {
            "files_pruned": len(batch),
            "claims_deleted": claims_deleted,
            "files_with_claims_remaining": remaining,
            "edges_swept": sweep["edges_deleted"],
            "nodes_swept": sweep["nodes_deleted"],
            "sweep_skipped": bool(sweep["skipped"]),
            "done": not batch and not sweep["skipped"] and swept == 0,
        }
    )
    return summary
