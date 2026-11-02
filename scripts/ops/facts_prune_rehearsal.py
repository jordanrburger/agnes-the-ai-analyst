#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from sqlalchemy.exc import ArgumentError

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

PROTECTED_DATABASE = "agnes"
TOTALLED_TABLES = ("claims", "nodes", "edges", "node_aliases")
SWEEP_RETRY_SECONDS = 5


class RehearsalRefused(Exception):
    pass


def _engine(dsn: str) -> sa.Engine:
    try:
        url = sa.engine.make_url(dsn)
    except ArgumentError as exc:
        raise RehearsalRefused("--dsn is not a postgresql:// URL") from exc
    if url.drivername == "postgresql":
        url = url.set(drivername="postgresql+psycopg")
    return sa.create_engine(url)


def _refuse_protected_database(conn: sa.Connection) -> str:
    name = str(conn.execute(sa.text("SELECT current_database()")).scalar())
    if name.lower() == PROTECTED_DATABASE:
        raise RehearsalRefused(f"database {name!r} is the production default; restore into a scratch database")
    return name


def _totals(conn: sa.Connection) -> dict[str, int]:
    return {
        table: int(conn.execute(sa.text(f"SELECT count(*) FROM {table}")).scalar() or 0) for table in TOTALLED_TABLES
    }


def _read_only_counts(engine: sa.Engine, selection: dict[str, list[list[str]]]) -> dict[str, Any]:
    from connectors.sharepoint.facts_exclusions import count_excluded, count_retained_copy_evidence

    with engine.connect() as conn:
        conn.execute(sa.text("SET TRANSACTION READ ONLY"))
        return {
            "selected": count_excluded(conn, selection),
            "totals": _totals(conn),
            "retained_copy_evidence": count_retained_copy_evidence(conn, selection),
        }


def rehearse(
    engine: sa.Engine, *, corpus_id: str, patterns: list[str], apply: bool, batch: int, sweep_limit: int
) -> dict[str, Any]:
    from connectors.sharepoint.facts_exclusions import prune_excluded_chunk
    from src.repositories.graph_pg import GraphPgRepository

    started = time.monotonic()
    with engine.connect() as conn:
        database = _refuse_protected_database(conn)
    selection = {corpus_id: [patterns]}
    report: dict[str, Any] = {
        "database": database,
        "corpus_id": corpus_id,
        "patterns": len(patterns),
        "applied": apply,
        "before": _read_only_counts(engine, selection),
    }
    if apply:
        graph = GraphPgRepository(engine)
        pruned = {"requests": 0, "files_pruned": 0, "claims_deleted": 0, "edges_swept": 0, "nodes_swept": 0}
        while True:
            chunk = prune_excluded_chunk(engine, graph, selection, max_files=batch, sweep_limit=sweep_limit)
            pruned["requests"] += 1
            for key in ("files_pruned", "claims_deleted", "edges_swept", "nodes_swept"):
                pruned[key] += int(chunk[key])
            if chunk["done"]:
                break
            if chunk["sweep_skipped"]:
                time.sleep(SWEEP_RETRY_SECONDS)
        report["pruned"] = pruned
        report["after"] = _read_only_counts(engine, selection)
    report["wall_seconds"] = round(time.monotonic() - started, 3)
    return report


def _print_report(report: dict[str, Any]) -> None:
    print(f"database={report['database']} corpus_id={report['corpus_id']} patterns={report['patterns']}")
    for label in ("before", "after"):
        if label in report:
            retained = report[label]["retained_copy_evidence"]
            retained_text = retained if retained is not None else "unavailable (corpus_file_sources has no rows)"
            print(f"{label}: selected={report[label]['selected']} totals={report[label]['totals']}")
            print(f"{label}: excluded files holding claims a kept byte-identical copy relies on: {retained_text}")
    if "pruned" in report:
        print(f"pruned: {report['pruned']}")
    print(f"wall_seconds={report['wall_seconds']}")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Rehearse a facts prune on a restored copy of the graph tables.")
    parser.add_argument("--dsn", required=True, help="Scratch database to run against; never named 'agnes'.")
    parser.add_argument("--corpus-id", required=True, help="Collection to prune.")
    parser.add_argument("--exclude-path", action="append", required=True, help="Glob; repeat for each pattern.")
    parser.add_argument("--batch", type=int, default=2000, help="Files whose claims one step deletes.")
    parser.add_argument("--sweep-limit", type=int, default=20000, help="Orphaned edges and nodes one step removes.")
    parser.add_argument("--apply", action="store_true", help="Delete. Without it the script only counts.")
    parser.add_argument("--json", nargs="?", const="-", help="Write the report as JSON to this path, or stdout.")
    return parser


def main(argv: list[str] | None = None) -> int:
    from connectors.sharepoint.facts_exclusions import normalize_exclude_paths

    args = _parser().parse_args(argv)
    if args.batch < 1 or args.sweep_limit < 1:
        print("refused: --batch and --sweep-limit must be at least 1", file=sys.stderr)
        return 2
    try:
        patterns = normalize_exclude_paths(args.exclude_path)
        if not patterns:
            raise RehearsalRefused("--exclude-path holds no pattern")
        report = rehearse(
            _engine(args.dsn),
            corpus_id=args.corpus_id,
            patterns=patterns,
            apply=args.apply,
            batch=args.batch,
            sweep_limit=args.sweep_limit,
        )
    except (RehearsalRefused, ValueError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    except sa.exc.OperationalError as exc:
        print(f"cannot use the database: {exc.orig}", file=sys.stderr)
        return 1
    if args.json == "-":
        print(json.dumps(report, indent=2))
        return 0
    _print_report(report)
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
