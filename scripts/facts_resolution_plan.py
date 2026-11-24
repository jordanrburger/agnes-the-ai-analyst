#!/usr/bin/env python3
"""Plan the Knowledge Graph merges that entity resolution would make, without making them.

Read-only unless `--write-keys` is given. It computes each name's matching keys with the
same rules as `features.graph_write_time_resolution`: the strict name, legal forms and a
trailing type word dropped, and the attributes the ontology marks with `identity`. Names
whose keys meet become one cluster. A cluster whose names were kept apart by an undo or a
separation is left out. The output has the same shape as `scripts/facts_merge_plan.py`, so
a person reviews it and applies it with `agnes admin graph merge --plan <file> --dry-run`.

It also suggests Identifying Attributes to mark, each with its role and how many Nodes it
would join on this graph beyond the rules already on. An identifier or alias is an attribute
on many Nodes of a type whose values are almost never repeated across name clusters: a Node
named by the value, or by a name ending in it ("Range Refresh P-0391" beside "Range
Refresh"), is not a repeat. It is proposed as an alias when its values join more Nodes
through their names than as exact values. A type's `name` is proposed as a person name when
nine in ten of its names are two to four words of letters and the person rules join more
Nodes than the names alone. A type's suggestions are listed in the order they build on each
other, each counted on top of the ones before it, so an attribute that joins nothing new is
left out; every attribute is tried again after each one is taken. Each lists a few pairs it would join and how
many of its joins put together Nodes holding different values of another identifier, the
sign of a wrong one; a person name also says how many of its joins would not happen without
initials, which no identifier can check. They are not used: try one with `--identity`, then mark it in the
ontology.

`--write-keys` stores every name's keys, with the documents that name each one, so turning
`graph_write_time_resolution` on later finds existing names. It also records every Node that
already holds several names as one group, so names merged before the upgrade stay together
when their documents are extracted again. A key lasts only while one of those documents does.
It merges nothing.

`--rebuild-keys` stores the same keys after dropping each name's stored automatic keys, in one transaction
per name, and drops those of names no longer in the graph; a document that is extracted again writes
its names' keys then. It builds a name's keys from the claims of the documents that name it and does
not group Nodes that were only joined by a rule. Use it after a change to how keys are built (names with
accents or in other scripts were stored as fragments before): `--write-keys` only adds, so the stale keys
would keep matching. Pass `--word-order` where `graph_word_order_key` is on: without it the word-order keys are dropped, as
the resolver does not use them, and the run says how many.
Reviewed merges and their collection scopes are kept. It is needed only where keys were stored,
that is where a resolution switch was on or `--write-keys` ran: check with
`SELECT count(*) FROM node_match_keys WHERE key_kind <> 'merge'`.

`--word-order` adds the word-order key, which joins names of three or more words that differ only in
which word they start from. Pass it only where `graph_word_order_key` is on, so the plan and the
stored keys match what the resolver does.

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
from src.facts.match_keys import (
    ALIAS,
    IDENTIFIER,
    MERGE,
    PERSON_NAME,
    WORDS,
    TypeIdentity,
    identity_from_models,
    match_keys,
    identity_role,
)
from src.facts.merge_plan import build_resolution_plan, plan_to_csv, redact_plan


def _effective_ontology_rows(conn) -> list[dict]:
    from src.semantic.effective import annotations_enabled, effective_rows_with

    rows = [dict(r) for r in conn.execute(sa.text("SELECT * FROM semantic_models")).mappings()]
    by_model: dict[str, list[dict]] = {}
    if rows and annotations_enabled():
        for annotation in conn.execute(
            sa.text(
                "SELECT * FROM semantic_annotations WHERE model_id = ANY(:ids) AND status = 'active' "
                "ORDER BY created_at, id"
            ),
            {"ids": [str(r["id"]) for r in rows]},
        ).mappings():
            by_model.setdefault(str(annotation["model_id"]), []).append(dict(annotation))
    return effective_rows_with(rows, by_model)


def _identity(engine, overrides: list[str]) -> tuple[dict[str, TypeIdentity], bool]:
    from src.repositories.graph_resolution_pg import ontology_models_from_rows

    try:
        with engine.connect() as conn:
            found = identity_from_models(ontology_models_from_rows(_effective_ontology_rows(conn)))
    except Exception as exc:  # noqa: BLE001
        print(f"warning: could not read the ontology's identity flags, using --identity only: {exc}", file=sys.stderr)
        return merge_overrides({}, overrides), False
    return merge_overrides(found, overrides), True


def merge_overrides(found: dict[str, TypeIdentity], overrides: list[str]) -> dict[str, TypeIdentity]:
    roles: dict[str, dict[str, set[str]]] = {
        type_: {
            IDENTIFIER: set(ident.identifiers),
            ALIAS: set(ident.aliases),
            PERSON_NAME: set(ident.person_names),
        }
        for type_, ident in found.items()
    }
    for item in overrides:
        target, _, raw_role = item.partition("=")
        type_, _, attr = target.partition(".")
        role = identity_role(True if raw_role.strip().lower() == "true" else raw_role)
        if not type_ or not attr or role is None:
            raise ValueError(f"--identity expects type.attr=role (true, alias or person_name), got {item!r}")
        by_role = roles.setdefault(type_, {IDENTIFIER: set(), ALIAS: set(), PERSON_NAME: set()})
        for attrs in by_role.values():
            attrs.discard(attr)
        by_role[role].add(attr)
    return {
        type_: TypeIdentity(
            identifiers=frozenset(r[IDENTIFIER]), aliases=frozenset(r[ALIAS]), person_names=frozenset(r[PERSON_NAME])
        )
        for type_, r in roles.items()
    }


def _write_keys(dsn: str, keys: dict) -> tuple[int, int]:
    from src.repositories.graph_resolution_pg import backfill_merge_groups, copy_alias_sources, write_keys

    written = 0
    engine = sa.create_engine(dsn)
    with engine.begin() as conn:
        for (type_, natural_key), alias_keys in keys.items():
            copy_alias_sources(conn, type_, [natural_key])
            written += len(write_keys(conn, type_, natural_key, alias_keys))
        groups = backfill_merge_groups(conn)
    return written, groups


def _claim_keys(conn, type_: str, natural_key: str, identity: dict[str, TypeIdentity], word_order: bool) -> list:
    rows = conn.execute(
        sa.text(
            "SELECT c.attrs FROM claims c "
            "JOIN node_aliases a ON a.fact_id = c.fact_id "
            "JOIN node_match_key_sources s ON s.type = a.type AND s.natural_key = a.natural_key "
            "AND s.corpus_file_id = c.corpus_file_id "
            "WHERE a.type = :type AND a.natural_key = :nk AND c.attrs IS NOT NULL ORDER BY c.id"
        ),
        {"type": type_, "nk": natural_key},
    )
    out: list = []
    for (attrs,) in rows:
        if isinstance(attrs, str):
            try:
                attrs = json.loads(attrs)
            except ValueError:
                continue
        if isinstance(attrs, dict):
            out.extend(match_keys(natural_key, type_, attrs, identity.get(type_), word_order=word_order))
    return out


def _rebuild_keys(dsn: str, keys: dict, identity: dict[str, TypeIdentity], word_order: bool) -> tuple[int, int]:
    from src.repositories.graph_resolution_pg import copy_alias_sources, rebuild_keys

    engine = sa.create_engine(dsn)
    with engine.connect() as conn:
        dropped_word_order = (
            0
            if word_order
            else conn.execute(
                sa.text("SELECT count(*) FROM node_match_keys WHERE key_kind = :kind"), {"kind": WORDS}
            ).scalar_one()
        )
        stored = {
            (type_, natural_key)
            for type_, natural_key in conn.execute(
                sa.text("SELECT DISTINCT type, natural_key FROM node_match_keys WHERE key_kind <> :merge"),
                {"merge": MERGE},
            )
        }
    for type_, natural_key in sorted(stored - keys.keys()):
        with engine.begin() as conn:
            rebuild_keys(conn, type_, natural_key, [])
    written = 0
    for (type_, natural_key), plan_keys in keys.items():
        with engine.begin() as conn:
            copy_alias_sources(conn, type_, [natural_key])
            found = _claim_keys(conn, type_, natural_key, identity, word_order)
            written += len(rebuild_keys(conn, type_, natural_key, list(dict.fromkeys([*plan_keys, *found]))))
    return written, dropped_word_order


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dsn", default=os.environ.get("DATABASE_URL"), help="Postgres DSN (default: $DATABASE_URL)")
    ap.add_argument("--identity", action="append", default=[], help="type.attr=role on top of the ontology's flags")
    ap.add_argument("--out", required=True, help="write the JSON plan to this path")
    ap.add_argument("--csv", dest="csv_out", help="also write a CSV for review to this path")
    ap.add_argument("--redact", action="store_true", help="hash entity names in the output")
    ap.add_argument("--write-keys", action="store_true", help="store every name's keys; merges nothing")
    ap.add_argument(
        "--rebuild-keys",
        action="store_true",
        help="like --write-keys, but first drops each name's stored automatic keys; reviewed merges stay",
    )
    ap.add_argument(
        "--word-order",
        action="store_true",
        help="include the word-order key; pass it only where features.graph_word_order_key is on",
    )
    args = ap.parse_args(argv)

    if not args.dsn:
        print("error: no DSN — pass --dsn or set DATABASE_URL", file=sys.stderr)
        return 2
    try:
        engine = read_only_engine(args.dsn)
        identity, ontology_read = _identity(engine, args.identity)
        with engine.connect() as conn:
            plan = build_resolution_plan(conn, identity=identity, word_order=args.word_order)
    except Exception as exc:  # noqa: BLE001
        print(f"error: could not build the plan: {exc}", file=sys.stderr)
        return 2

    keys = plan.pop("keys")
    store_keys = args.write_keys or args.rebuild_keys
    if store_keys and not ontology_read:
        print(
            "error: --write-keys and --rebuild-keys need the ontology's identity flags; no plan or key was written",
            file=sys.stderr,
        )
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
        f"{plan['excluded']['different_collections']} across collections (review only), "
        f"{plan['excluded']['kept_apart']} kept apart, {plan['ambiguous_initials']} ambiguous initial(s)"
    )
    for suggestion in plan["identity_suggestions"]:
        target = f"{suggestion['type']}.{suggestion['attr']}"
        flag = "true" if suggestion["role"] == IDENTIFIER else suggestion["role"]
        print(
            f"suggest identity: {target} as {suggestion['role']}, joins {suggestion['joins']} node(s), "
            f"{suggestion['conflicts']} with a conflicting identifier (--identity {target}={flag})"
        )
        if "initial_only_joins" in suggestion:
            print(f"  {suggestion['initial_only_joins']} of its joins rest on an initial alone")
        for left, right in suggestion["examples"]:
            print(f"  e.g. {left} + {right}")
    if store_keys:
        try:
            if args.rebuild_keys:
                written, dropped = _rebuild_keys(args.dsn, keys, identity, args.word_order)
                print(f"{written} key(s) rebuilt")
                if dropped:
                    print(
                        f"{dropped} word-order key(s) dropped; rerun with --word-order before turning graph_word_order_key on"
                    )
            else:
                written, groups = _write_keys(args.dsn, keys)
                print(f"{written} key(s) written, {groups} existing merged Node(s) kept together")
        except Exception as exc:  # noqa: BLE001
            print(f"error: could not write keys: {exc}", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
