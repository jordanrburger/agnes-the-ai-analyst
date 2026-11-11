#!/usr/bin/env python3
"""Build a reviewable list of duplicate Knowledge Graph Nodes to merge.

Read-only: the connection refuses writes. Only `exact_core` name matches are
used, because the looser rules chain unrelated names into one cluster. With
`--anchors`, only clusters that resolve to exactly one listed real entity are
kept. A person reviews the output, sets `allow_disjoint` where it is right,
and applies it with `agnes admin graph merge --plan <file> --dry-run`.

Usage::

    scripts/facts_merge_plan.py --dsn postgresql://... --out plan.json --csv plan.csv
    scripts/facts_merge_plan.py --anchors entities.txt --out plan.json --redact

An anchors file has one entity per line, `client:Northwind Trading` or plain
`Northwind Trading` for any type. Lines starting with `#` are ignored.
`--redact` hashes every name, for sharing outside the instance's operators.

Exit codes: 0 the plan was written, 2 it could not be built.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.facts_fragmentation_report import _redactor, read_only_engine
from src.facts.merge_plan import build_plan, parse_anchors, plan_to_csv, redact_plan
from src.facts.resolution import DEFAULT_MAX_BLOCK


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dsn", default=os.environ.get("DATABASE_URL"), help="Postgres DSN (default: $DATABASE_URL)")
    ap.add_argument("--anchors", help="keep only clusters resolving to exactly one entity in this file")
    ap.add_argument("--max-block", type=int, default=DEFAULT_MAX_BLOCK, help="skip blocks larger than this")
    ap.add_argument("--out", required=True, help="write the JSON plan to this path")
    ap.add_argument("--csv", dest="csv_out", help="also write a CSV for review to this path")
    ap.add_argument("--redact", action="store_true", help="hash entity names in the output")
    args = ap.parse_args(argv)

    if not args.dsn:
        print("error: no DSN — pass --dsn or set DATABASE_URL", file=sys.stderr)
        return 2
    anchors = None
    if args.anchors:
        try:
            anchors = parse_anchors(Path(args.anchors).read_text(encoding="utf-8").splitlines())
        except OSError as exc:
            print(f"error: could not read {args.anchors}: {exc}", file=sys.stderr)
            return 2
        if not anchors:
            print(f"error: {args.anchors} lists no entities", file=sys.stderr)
            return 2

    try:
        engine = read_only_engine(args.dsn)
        with engine.connect() as conn:
            plan = build_plan(conn, anchors=anchors, max_block=args.max_block)
    except Exception as exc:  # noqa: BLE001 — operator-facing: a clean message, never a traceback
        print(f"error: could not build the plan: {exc}", file=sys.stderr)
        return 2

    if args.redact:
        plan = redact_plan(plan, _redactor(True, secrets.token_bytes(16)))
    try:
        Path(args.out).write_text(json.dumps(plan, indent=2, sort_keys=True), encoding="utf-8")
        if args.csv_out:
            Path(args.csv_out).write_text(plan_to_csv(plan), encoding="utf-8")
    except OSError as exc:
        print(f"error: could not write the plan: {exc}", file=sys.stderr)
        return 2

    totals = plan["totals"]
    print(
        f"{totals['merges']} cluster(s), {totals['nodes_to_remove']} node(s) to merge away, "
        f"{totals['disjoint']} with evidence in disjoint collections"
    )
    if anchors is not None:
        print(
            f"left out: {plan['excluded']['no_anchor']} with no anchor, {plan['excluded']['ambiguous_anchor']} ambiguous"
        )
    if plan["skipped_blocks"]:
        print(f"INCOMPLETE: {len(plan['skipped_blocks'])} block(s) exceeded --max-block and were skipped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
