#!/usr/bin/env python3
"""Plan the Knowledge Graph merges that entity resolution would make, without making them.

Read-only unless `--write-keys` is given. It computes each name's matching keys with the
same rules as `features.graph_write_time_resolution`: the strict name, legal forms and a
trailing type word dropped, and the attributes the ontology marks with `identity`. Names
whose keys meet become one cluster. A cluster whose names were kept apart by an undo or a
separation is left out. The output has the same shape as `scripts/facts_merge_plan.py`, so
a person reviews it and applies it with `agnes admin graph merge --plan <file> --dry-run`.

It also lists attributes that look like identifiers (present on many Nodes of a type, and
almost never repeated) as suggestions to mark with `identity: true`. They are not used.

`--write-keys` stores every name's keys, with the documents that name each one, so turning
`graph_write_time_resolution` on later finds existing names. A key lasts only while one of
those documents does. It merges nothing.

Usage::

    scripts/facts_resolution_plan.py --dsn postgresql://... --out plan.json --csv plan.csv --redact
    scripts/facts_resolution_plan.py --identity product.sku=true --identity person.name=person_name --out plan.json

Exit codes: 0 the plan was written, 2 it could not be built.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
from pathlib import Path

import sqlalchemy as sa

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.facts_fragmentation_report import _redactor, read_only_engine
from src.facts.match_keys import TypeIdentity, identity_from_mapping, identity_from_models
from src.facts.merge_plan import build_resolution_plan, plan_to_csv, redact_plan


def _identity(conn, overrides: list[str]) -> dict[str, TypeIdentity]:
    from src.repositories.graph_resolution_pg import ontology_models_from_rows

    rows = conn.execute(sa.text("SELECT document_json FROM semantic_models")).mappings().all()
    found = identity_from_models(ontology_models_from_rows(rows))
    if not overrides:
        return found
    raw: dict[str, dict[str, str]] = {}
    for item in overrides:
        target, _, role = item.partition("=")
        type_, _, attr = target.partition(".")
        if not type_ or not attr or not role:
            raise ValueError(f"--identity expects type.attr=role, got {item!r}")
        raw.setdefault(type_, {})[attr] = role
    found.update(identity_from_mapping(raw))
    return found


def _write_keys(dsn: str, keys: dict) -> int:
    from src.repositories.graph_resolution_pg import copy_alias_sources, write_keys

    written = 0
    engine = sa.create_engine(dsn)
    with engine.begin() as conn:
        for (type_, natural_key), alias_keys in keys.items():
            copy_alias_sources(conn, type_, [natural_key])
            written += len(write_keys(conn, type_, natural_key, alias_keys))
    return written


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dsn", default=os.environ.get("DATABASE_URL"), help="Postgres DSN (default: $DATABASE_URL)")
    ap.add_argument("--identity", action="append", default=[], help="type.attr=role on top of the ontology's flags")
    ap.add_argument("--out", required=True, help="write the JSON plan to this path")
    ap.add_argument("--csv", dest="csv_out", help="also write a CSV for review to this path")
    ap.add_argument("--redact", action="store_true", help="hash entity names in the output")
    ap.add_argument("--write-keys", action="store_true", help="store every name's keys; merges nothing")
    args = ap.parse_args(argv)

    if not args.dsn:
        print("error: no DSN — pass --dsn or set DATABASE_URL", file=sys.stderr)
        return 2
    try:
        engine = read_only_engine(args.dsn)
        with engine.connect() as conn:
            identity = _identity(conn, args.identity)
            plan = build_resolution_plan(conn, identity=identity)
    except Exception as exc:  # noqa: BLE001 — operator-facing: a clean message, never a traceback
        print(f"error: could not build the plan: {exc}", file=sys.stderr)
        return 2

    keys = plan.pop("keys")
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
        f"{plan['excluded']['different_collections']} across collections (review only), "
        f"{plan['excluded']['kept_apart']} kept apart, {plan['ambiguous_initials']} ambiguous initial(s)"
    )
    for suggestion in plan["identifier_suggestions"]:
        print(f"suggest identity: {suggestion['type']}.{suggestion['attr']} on {suggestion['nodes']} node(s)")
    if args.write_keys:
        try:
            print(f"{_write_keys(args.dsn, keys)} key(s) written")
        except Exception as exc:  # noqa: BLE001 — operator-facing: a clean message, never a traceback
            print(f"error: could not write keys: {exc}", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
