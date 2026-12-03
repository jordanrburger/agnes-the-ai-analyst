from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Sequence
from datetime import UTC, date, datetime, time
from typing import Any

import sqlalchemy as sa

MAX_EXCLUDE_PATTERNS = 200
MAX_EXCLUDE_PATTERN_CHARS = 512
_EXTRACT_SINCE_SYNTAX = re.compile(r"\d{4}-\d{2}-\d{2}")
EXCLUDED_STATUS = "skipped-excluded"

ExcludedSelection = dict[str, list[list[str]]]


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


def extract_since_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("facts_extract_since"))


def normalize_extract_since(raw: Any) -> str:
    if not isinstance(raw, str):
        raise TypeError("extract_since must be a date written YYYY-MM-DD")
    if not _EXTRACT_SINCE_SYNTAX.fullmatch(raw.strip()):
        raise ValueError("extract_since must be a date written YYYY-MM-DD")
    try:
        return date.fromisoformat(raw.strip()).isoformat()
    except ValueError as exc:
        raise ValueError("extract_since must be a date written YYYY-MM-DD") from exc


def stored_extract_since(connection: dict[str, Any] | None) -> str | None:
    raw = ((((connection or {}).get("config") or {}).get("extraction") or {}).get("facts") or {}).get("extract_since")
    try:
        return normalize_extract_since(raw)
    except (TypeError, ValueError):
        return None


def resolve_extract_since(connection: dict[str, Any] | None) -> datetime | None:
    if not connection or not extract_since_enabled():
        return None
    stored = stored_extract_since(connection)
    return datetime.combine(date.fromisoformat(stored), time.min, tzinfo=UTC) if stored else None


def modified_before(modified_at: Any, since: datetime | None) -> bool:
    if since is None:
        return False
    if isinstance(modified_at, str):
        try:
            modified_at = datetime.fromisoformat(modified_at)
        except ValueError:
            return True
    if not isinstance(modified_at, datetime):
        return True
    if modified_at.tzinfo is None:
        modified_at = modified_at.replace(tzinfo=UTC)
    return modified_at < since


def _same_char(pattern_char: str, text_char: str) -> bool:
    return pattern_char in ("?", text_char) or pattern_char.lower() == text_char.lower()


def _segment_at(text: str, segment: str, pos: int) -> bool:
    return all(_same_char(ch, text[pos + i]) for i, ch in enumerate(segment))


def _find_segment(text: str, segment: str, start: int, stop: int) -> int:
    for pos in range(start, stop - len(segment) + 1):
        if _segment_at(text, segment, pos):
            return pos
    return -1


def glob_match(text: str, pattern: str) -> bool:
    parts = pattern.split("*")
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
    *,
    named: bool = False,
) -> Iterator[dict[str, Any]]:
    from connectors.sharepoint.facts_extraction import _partition_of

    if partition is not None and partition[1] > 1:
        rows = [row for row in rows if _partition_of(str(row["id"]), partition[1]) == partition[0]]
    patterns = resolve_exclude_paths(connection)
    since = None if named else resolve_extract_since(connection)
    modified: dict[str, Any] = {}
    if since is not None:
        from src.repositories import corpus_file_sources_repo

        rows = list(rows)
        modified = corpus_file_sources_repo().source_modified_at_for([str(row["id"]) for row in rows])
    for row in rows:
        file_id = str(row["id"])
        status = (docs_state.get(file_id) or {}).get("status")
        if patterns and path_is_excluded(row.get("path"), patterns):
            report.docs_skipped_excluded += 1
            if status not in (EXCLUDED_STATUS, "batch-submitted"):
                docs_state[file_id] = _excluded_entry()
            continue
        held_back = file_id in modified and status != "batch-submitted" and modified_before(modified[file_id], since)
        if held_back:
            report.docs_skipped_before_since += 1
            continue
        yield row


def _excluded_where(selection: ExcludedSelection, alias: str = "f") -> tuple[str, dict[str, Any]]:
    clauses: list[str] = []
    params: dict[str, Any] = {}
    for index, (corpus_id, pattern_sets) in enumerate(selection.items()):
        params[f"corpus_{index}"] = corpus_id
        matches = []
        for set_index, patterns in enumerate(pattern_sets):
            params[f"likes_{index}_{set_index}"] = [glob_to_like(p) for p in patterns]
            matches.append(f"{alias}.path ILIKE ANY(:likes_{index}_{set_index})")
        clauses.append(f"({alias}.corpus_id = :corpus_{index} AND {' AND '.join(matches)})")
    return f"({' OR '.join(clauses)})" if clauses else "false", params


def _has_kept_copy(selection: ExcludedSelection) -> str:
    kept_where, _ = _excluded_where(selection, alias="k")
    return (
        "EXISTS (SELECT 1 FROM corpus_file_sources own "
        "JOIN corpus_file_sources copy ON copy.corpus_id = own.corpus_id "
        "AND copy.source_doc_id = own.source_doc_id AND copy.corpus_file_id <> own.corpus_file_id "
        "JOIN corpus_files k ON k.id = copy.corpus_file_id "
        f"WHERE own.corpus_file_id = f.id AND ({kept_where}) IS NOT TRUE "
        "AND (k.processing_status = 'indexed' OR EXISTS (SELECT 1 FROM sharepoint_connection_state s "
        "WHERE s.kind = 'facts' AND s.payload -> 'docs' -> k.id ->> 'status' = 'done') "
        "OR EXISTS (SELECT 1 FROM sharepoint_facts_docs d WHERE d.doc_key = k.id AND d.entry ->> 'status' = 'done') "
        "OR k.id = ANY(:legacy_done)))"
    )


def file_sources_present(conn: Any) -> bool:
    if not conn.execute(sa.text("SELECT to_regclass('corpus_file_sources') IS NOT NULL")).scalar():
        return False
    return bool(conn.execute(sa.text("SELECT EXISTS (SELECT 1 FROM corpus_file_sources)")).scalar())


def count_excluded(conn: Any, selection: ExcludedSelection, legacy_done: Sequence[str] = ()) -> dict[str, int]:
    where, params = _excluded_where(selection)
    row = conn.execute(
        sa.text(
            "SELECT count(*) FILTER (WHERE NOT kept.is_kept) AS files, "
            "count(cc.n) FILTER (WHERE NOT kept.is_kept) AS with_claims, "
            "coalesce(sum(cc.n) FILTER (WHERE NOT kept.is_kept), 0) AS claims, "
            "count(cc.n) FILTER (WHERE kept.is_kept) AS files_kept, "
            "coalesce(sum(cc.n) FILTER (WHERE kept.is_kept), 0) AS claims_kept "
            "FROM corpus_files f LEFT JOIN LATERAL "
            "(SELECT count(*) AS n FROM claims c WHERE c.corpus_file_id = f.id HAVING count(*) > 0) cc ON true "
            f"CROSS JOIN LATERAL (SELECT cc.n IS NOT NULL AND {_has_kept_copy(selection)} AS is_kept) kept "
            f"WHERE {where}"
        ),
        {**params, "legacy_done": list(legacy_done)},
    ).one()
    return {
        "files_excluded": int(row[0]),
        "files_with_claims": int(row[1]),
        "claims": int(row[2]),
        "files_kept_for_copy": int(row[3]),
        "claims_kept_for_copy": int(row[4]),
    }


def excluded_path_filter(connection: dict[str, Any]) -> dict[str, Any]:
    patterns = resolve_exclude_paths(connection)
    return {"excluded_path_likes": [glob_to_like(p) for p in patterns]} if patterns else {}


def _next_files_with_claims(conn: Any, selection: ExcludedSelection, limit: int) -> list[str]:
    where, params = _excluded_where(selection)
    rows = conn.execute(
        sa.text(
            f"SELECT f.id FROM corpus_files f WHERE {where} "
            "AND EXISTS (SELECT 1 FROM claims c WHERE c.corpus_file_id = f.id) "
            f"AND NOT {_has_kept_copy(selection)} ORDER BY f.id LIMIT :limit"
        ),
        {**params, "limit": limit, "legacy_done": []},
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


def sweep_orphans_chunk(*, limit: int, grace_seconds: int | None = None, engine: Any = None) -> dict[str, Any]:
    from src.db_pg import get_engine
    from src.repositories.graph_pg import _ORPHAN_SWEEP_GRACE_S, _SWEEP_LOCK_ID

    grace = _ORPHAN_SWEEP_GRACE_S if grace_seconds is None else grace_seconds
    with (engine or get_engine()).begin() as conn:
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


def _refuse_while_extracting(connection_ids: Iterable[str]) -> None:
    from connectors.sharepoint.facts_extraction import load_state
    from connectors.sharepoint.state_store import any_facts_pass_running

    connection_ids = list(connection_ids)
    running = [connection_id for connection_id in connection_ids if any_facts_pass_running(connection_id)]
    if running:
        raise PruneRefused(
            "facts_extraction_running",
            f"A facts-extraction pass is running for connection {', '.join(running)}; try again after it.",
        )
    in_flight = sum(
        1
        for connection_id in connection_ids
        for entry in (load_state(connection_id).get("docs") or {}).values()
        if isinstance(entry, dict) and entry.get("status") == "batch-submitted"
    )
    if in_flight:
        raise PruneRefused(
            "facts_batch_in_flight",
            f"{in_flight} document(s) are still in a submitted extraction batch; prune once it is collected.",
        )


def _unimported_done(connection_ids: Iterable[str]) -> list[str]:
    from connectors.sharepoint.state_store import unimported_legacy

    done: set[str] = set()
    for connection_id in connection_ids:
        docs = (unimported_legacy("facts", connection_id) or {}).get("docs") or {}
        done.update(str(k) for k, v in docs.items() if isinstance(v, dict) and v.get("status") == "done")
    return sorted(done)


def _prune_plan(connection: dict[str, Any]) -> tuple[ExcludedSelection, set[str], int]:
    from src.repositories import source_connections_repo

    connection_id = str(connection.get("id"))
    patterns = resolve_exclude_paths(connection)
    others = [o for o in source_connections_repo().list(source_type="sharepoint") if str(o.get("id")) != connection_id]
    selection: ExcludedSelection = {}
    feeding = {connection_id}
    skipped = 0
    for corpus_id in collection_ids_for(connection):
        sharing = [o for o in others if corpus_id in collection_ids_for(o)]
        other_sets = [resolve_exclude_paths(o) for o in sharing]
        if not all(other_sets):
            skipped += 1
            continue
        selection[corpus_id] = [patterns, *other_sets]
        feeding |= {str(o.get("id")) for o in sharing}
    return selection, feeding, skipped


def _excluded_entry() -> dict[str, str]:
    return {"status": EXCLUDED_STATUS, "at": datetime.now(UTC).isoformat()}


def _mark_pruned(connection_ids: Iterable[str], file_ids: Sequence[str]) -> None:
    from connectors.sharepoint.state_store import merge_docs

    entries = {file_id: _excluded_entry() for file_id in file_ids}
    for connection_id in connection_ids:
        merge_docs("facts", connection_id, set_entries=entries)


def prune_excluded_chunk(
    engine: Any,
    graph: Any,
    selection: ExcludedSelection,
    *,
    max_files: int,
    sweep_limit: int,
    ledgers: Iterable[str] = (),
) -> dict[str, Any]:
    with engine.connect() as conn:
        batch = _next_files_with_claims(conn, selection, max_files + 1)
    more_files = len(batch) > max_files
    batch = batch[:max_files]
    _mark_pruned(ledgers, batch)
    claims_deleted = sum(graph.delete_claims_for_file(file_id) for file_id in batch)
    sweep: dict[str, Any] = {"edges_deleted": 0, "nodes_deleted": 0, "skipped": False}
    if not more_files:
        sweep = sweep_orphans_chunk(limit=sweep_limit, engine=engine)
    swept = sweep["edges_deleted"] + sweep["nodes_deleted"]
    done = not batch and not sweep["skipped"] and swept == 0
    chunk: dict[str, Any] = {
        "files_pruned": len(batch),
        "claims_deleted": claims_deleted,
        "more_files": more_files,
        "edges_swept": sweep["edges_deleted"],
        "nodes_swept": sweep["nodes_deleted"],
        "sweep_skipped": bool(sweep["skipped"]),
        "done": done,
    }
    if done:
        with engine.connect() as conn:
            counts = count_excluded(conn, selection)
        chunk["files_kept_for_copy"] = counts["files_kept_for_copy"]
        chunk["claims_kept_for_copy"] = counts["claims_kept_for_copy"]
    return chunk


def prune_excluded_evidence(
    connection: dict[str, Any], *, dry_run: bool, max_files: int, sweep_limit: int
) -> dict[str, Any]:
    from src.db_pg import get_engine
    from src.repositories import graph_repo

    selection, feeding, skipped = _prune_plan(connection)
    summary: dict[str, Any] = {
        "connection_id": str(connection.get("id")),
        "dry_run": dry_run,
        "patterns": len(resolve_exclude_paths(connection)),
        "shared_collections_skipped": skipped,
    }
    engine = get_engine()
    if dry_run:
        with engine.connect() as conn:
            summary.update(count_excluded(conn, selection, _unimported_done(feeding)))
        return summary
    _refuse_while_extracting(sorted(feeding))
    ledgers = sorted(feeding)
    summary.update(
        prune_excluded_chunk(
            engine, graph_repo(), selection, max_files=max_files, sweep_limit=sweep_limit, ledgers=ledgers
        )
    )
    return summary
