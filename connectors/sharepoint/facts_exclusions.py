from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa

MAX_EXCLUDE_PATTERNS = 200
MAX_EXCLUDE_PATTERN_CHARS = 512
EXCLUDED_STATUS = "skipped-excluded"


class PruneRefused(Exception):
    def __init__(self, error: str, message: str) -> None:
        super().__init__(message)
        self.error = error
        self.message = message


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
        raise TypeError("exclude_paths must be a list of glob strings")
    out: list[str] = []
    seen: set = set()
    for item in raw:
        if not isinstance(item, str):
            raise TypeError("exclude_paths entries must be strings")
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
    return [p.strip() for p in raw if isinstance(p, str) and p.strip()]


def resolve_exclude_paths(connection: dict[str, Any] | None) -> list[str]:
    if not connection or not exclude_paths_enabled():
        return []
    return stored_exclude_paths(connection)


def _segment_at(text: str, segment: str, pos: int) -> bool:
    return all(ch == "?" or ch == text[pos + i] for i, ch in enumerate(segment))


def _find_segment(text: str, segment: str, start: int, stop: int) -> int:
    for pos in range(start, stop - len(segment) + 1):
        if _segment_at(text, segment, pos):
            return pos
    return -1


def glob_match(text: str, pattern: str) -> bool:
    text, parts = text.lower(), pattern.lower().split("*")
    head, tail = parts[0], parts[-1]
    if len(parts) == 1:
        return len(text) == len(head) and _segment_at(text, head, 0)
    if len(head) + len(tail) > len(text):
        return False
    if not (_segment_at(text, head, 0) and _segment_at(text, tail, len(text) - len(tail))):
        return False
    pos, stop = len(head), len(text) - len(tail)
    for segment in parts[1:-1]:
        found = _find_segment(text, segment, pos, stop)
        if found < 0:
            return False
        pos = found + len(segment)
    return True


def glob_to_like(pattern: str) -> str:
    out = []
    for ch in pattern:
        if ch == "*":
            out.append("%")
        elif ch == "?":
            out.append("_")
        elif ch in "%_\\":
            out.append("\\" + ch)
        else:
            out.append(ch)
    return "".join(out)


def path_is_excluded(path: str | None, patterns: Sequence[str]) -> bool:
    if not path or not patterns:
        return False
    return any(glob_match(path, pattern) for pattern in patterns)


def included_files(
    rows: Iterable[dict[str, Any]],
    connection: dict[str, Any],
    report: Any,
    partition: tuple[int, int] | None,
    docs_state: dict[str, Any],
) -> Iterator[dict[str, Any]]:
    from connectors.sharepoint.facts_extraction import _partition_of

    patterns = resolve_exclude_paths(connection)
    for row in rows:
        if not (patterns and path_is_excluded(row.get("path"), patterns)):
            yield row
            continue
        file_id = str(row["id"])
        if partition is not None and partition[1] > 1 and _partition_of(file_id, partition[1]) != partition[0]:
            continue
        report.docs_skipped_excluded += 1
        status = (docs_state.get(file_id) or {}).get("status")
        if status not in (EXCLUDED_STATUS, "batch-submitted"):
            docs_state[file_id] = {"status": EXCLUDED_STATUS, "at": datetime.now(UTC).isoformat()}


def shared_collection_ids(connection: dict[str, Any]) -> set[str]:
    from src.repositories import source_connections_repo

    own = set(collection_ids_for(connection))
    shared: set[str] = set()
    for other in source_connections_repo().list(source_type="sharepoint"):
        if str(other.get("id")) != str(connection.get("id")):
            shared |= own & set(collection_ids_for(other))
    return shared


_EXCLUDED_WHERE = "f.corpus_id = ANY(:corpus_ids) AND f.path ILIKE ANY(:likes)"


def _excluded_params(corpus_ids: list[str], patterns: Sequence[str]) -> dict[str, Any]:
    return {"corpus_ids": corpus_ids, "likes": [glob_to_like(p) for p in patterns]}


def _count_excluded(conn: Any, params: dict[str, Any]) -> dict[str, int]:
    row = conn.execute(
        sa.text(
            "SELECT count(*) AS files, count(cc.n) AS with_claims, coalesce(sum(cc.n), 0) AS claims "
            "FROM corpus_files f LEFT JOIN LATERAL "
            "(SELECT count(*) AS n FROM claims c WHERE c.corpus_file_id = f.id HAVING count(*) > 0) cc ON true "
            f"WHERE {_EXCLUDED_WHERE}"
        ),
        params,
    ).one()
    return {"files_excluded": int(row[0]), "files_with_claims": int(row[1]), "claims": int(row[2])}


def currently_excluded_file_ids(connection: dict[str, Any]) -> set[str]:
    from src.db_pg import get_engine

    patterns = resolve_exclude_paths(connection)
    if not patterns:
        return set()
    with get_engine().connect() as conn:
        rows = conn.execute(
            sa.text(f"SELECT f.id FROM corpus_files f WHERE {_EXCLUDED_WHERE}"),
            _excluded_params(collection_ids_for(connection), patterns),
        ).all()
    return {str(r[0]) for r in rows}


def _next_files_with_claims(conn: Any, params: dict[str, Any], limit: int) -> list[str]:
    rows = conn.execute(
        sa.text(
            f"SELECT f.id FROM corpus_files f WHERE {_EXCLUDED_WHERE} "
            "AND EXISTS (SELECT 1 FROM claims c WHERE c.corpus_file_id = f.id) ORDER BY f.id LIMIT :limit"
        ),
        {**params, "limit": limit},
    ).all()
    return [str(r[0]) for r in rows]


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


def _refuse_while_extracting(connection_id: str) -> None:
    from connectors.sharepoint.facts_extraction import load_state
    from connectors.sharepoint.state_store import any_facts_pass_running

    if any_facts_pass_running(connection_id):
        raise PruneRefused(
            "facts_extraction_running", "A facts-extraction pass is running for this connection; try again after it."
        )
    in_flight = sum(
        1
        for entry in (load_state(connection_id).get("docs") or {}).values()
        if isinstance(entry, dict) and entry.get("status") == "batch-submitted"
    )
    if in_flight:
        raise PruneRefused(
            "facts_batch_in_flight",
            f"{in_flight} document(s) are still in a submitted extraction batch; prune once it is collected.",
        )


def prune_excluded_evidence(
    connection: dict[str, Any], *, dry_run: bool, max_files: int, sweep_limit: int
) -> dict[str, Any]:
    from src.db_pg import get_engine
    from src.repositories import graph_repo

    connection_id = str(connection.get("id"))
    patterns = resolve_exclude_paths(connection)
    shared = shared_collection_ids(connection)
    corpus_ids = [cid for cid in collection_ids_for(connection) if cid not in shared]
    params = _excluded_params(corpus_ids, patterns)
    summary: dict[str, Any] = {
        "connection_id": connection_id,
        "dry_run": dry_run,
        "patterns": len(patterns),
        "shared_collections_skipped": len(shared),
    }
    if dry_run:
        with get_engine().connect() as conn:
            summary.update(_count_excluded(conn, params))
        return summary
    _refuse_while_extracting(connection_id)
    with get_engine().connect() as conn:
        batch = _next_files_with_claims(conn, params, max_files + 1)
    more_files = len(batch) > max_files
    batch = batch[:max_files]
    graph = graph_repo()
    claims_deleted = sum(graph.delete_claims_for_file(file_id) for file_id in batch)
    sweep: dict[str, Any] = {"edges_deleted": 0, "nodes_deleted": 0, "skipped": False}
    if not more_files:
        sweep = sweep_orphans_chunk(limit=sweep_limit)
    swept = sweep["edges_deleted"] + sweep["nodes_deleted"]
    summary.update(
        {
            "files_pruned": len(batch),
            "claims_deleted": claims_deleted,
            "more_files": more_files,
            "edges_swept": sweep["edges_deleted"],
            "nodes_swept": sweep["nodes_deleted"],
            "sweep_skipped": bool(sweep["skipped"]),
            "done": not batch and not sweep["skipped"] and swept == 0,
        }
    )
    return summary
