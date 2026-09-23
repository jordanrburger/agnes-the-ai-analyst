#!/usr/bin/env python3
"""How fragmented is this instance's fact graph? (read-only audit)

Why this exists
---------------
Node identity in the fact graph is a deterministic slug, and merging is
exact string equality on it. That property is load-bearing — it is what
makes an upsert an idempotent merge and a re-run safe — but its cost is
that "Acme Corp", "Acme Corporation" and "ACME" are three nodes. Nothing
downstream notices: traversal, facets, type-map counts and every aggregate
answer are computed over the split and come back looking fine.

So before anyone builds a better resolver, this reports the size of the
problem on real data. It answers three questions:

1. **How many nodes are surplus?** Per type: how many facts would disappear
   if every near-duplicate cluster collapsed to one entity. If this is
   negligible, the honest conclusion is to build nothing.
2. **How much does today's mechanism already catch?** The ingest path
   already proposes `possible_duplicate_of` edges from two narrow rules.
   This counts the clusters those rules do NOT reach, which is the only
   part a new resolver would have to earn. It models the RULES only, not
   the whole ingest path: a fact matching more than
   `_MAX_DUPLICATE_CANDIDATES_PER_FACT` existing aliases has its entire
   group skipped, and the scan runs only at the moment a fact is minted,
   against the pool as it stood then. Neither is reconstructible from a
   snapshot of the graph, so `missed-now` is a LOWER bound on what ingest
   actually fails to propose — it understates the case for building a
   resolver rather than overstating it.
3. **How dangerous would auto-merging be?** A cluster whose facts are
   evidenced by DISJOINT collections is one where a wrong merge joins two
   tenants' data — under this codebase's access model a confidentiality
   failure, not a quality one. Those are counted separately.

It is strictly read-only: the connection is opened with
``default_transaction_read_only`` as a libpq startup option, so every
transaction on it refuses writes and a bug here cannot change the graph.
It is safe to run against a live instance.

Usage::

    scripts/facts_fragmentation_report.py --dsn postgresql://...
    DATABASE_URL=postgresql://... scripts/facts_fragmentation_report.py
    scripts/facts_fragmentation_report.py --json report.json --redact

``--redact`` replaces every entity name with a short stable hash. Use it
when the output is going anywhere outside the instance's operators: the
sampled names are real client, person and engagement names.

Exit codes: ``0`` the audit ran, ``2`` it could not (no DSN, unreachable
database, no fact-graph tables).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import sys
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any, NamedTuple

import sqlalchemy as sa

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.facts.resolution import (
    DEFAULT_MAX_BLOCK,
    TIERS,
    Name,
    candidate_pairs,
    cluster,
    fact_level_summary,
    normalize,
)


def _current_rule():
    """The ingest path's own candidate rule, imported rather than restated —
    a re-implementation here would drift and quietly flatter the baseline.
    Returns ``None`` if it cannot be imported, and the report then omits the
    comparison instead of guessing at it."""
    try:
        from src.repositories.facts_pg import _duplicate_candidate_reason

        return _duplicate_candidate_reason
    except Exception:  # noqa: BLE001 — the comparison is optional; never fail the audit for it
        return None


def read_only_engine(dsn: str) -> sa.Engine:
    """An engine whose every transaction is read-only.

    The setting has to arrive with the CONNECTION, not as a later
    ``SET``: ``default_transaction_read_only`` only governs transactions
    that begin AFTER it runs, and by the time a `SET` has executed, the
    connection's first transaction is already open and still writable —
    the exact shape that makes a "read-only" claim quietly untrue. Passing
    it as a libpq startup option applies it before any transaction exists.

    REPEATABLE READ because the audit is several statements pointed at a
    LIVE instance. Under the default READ COMMITTED each statement takes a
    fresh snapshot, so an ingest or a merge landing mid-audit produces one
    report describing two different graphs — old alias ownership scored
    against new counts and new evidence. Every read here runs in the single
    transaction SQLAlchemy opens on first use, so one snapshot covers it.
    """
    return sa.create_engine(
        dsn,
        isolation_level="REPEATABLE READ",
        connect_args={"options": "-c default_transaction_read_only=on"},
    )


#: `--tiers` picks WHICH rules may join a cluster. It does not set their
#: precedence: `classify` returns the strongest rule that fires, which is a
#: property of the rules themselves, and the cumulative breakdown always
#: follows the built-in trust order.
_TIERS_HELP = (
    "comma-separated similarity tiers to SELECT, from "
    f"{','.join(TIERS)} (default: all). The order you pass them in is ignored — "
    "results always follow the built-in strongest-first trust order."
)


def write_json(path: str, payload: dict) -> str | None:
    """Write the report, returning a concise problem description or ``None``.

    The command's contract is "exit 2 with a clean message" whenever it
    cannot produce its output, and a missing parent directory, a denied
    permission or a full filesystem used to escape the audit's exception
    boundary entirely — traceback, exit 1, after the console report had
    already printed.
    """
    try:
        Path(path).write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    except (OSError, TypeError, ValueError) as exc:
        return f"could not write {path}: {exc}"
    return None


def _redactor(enabled: bool, salt: bytes = b""):
    """Replace an entity name with a short KEYED digest.

    Keyed, not a bare hash: a slug is short and drawn from a small real-world
    vocabulary, so an unsalted SHA-256 prefix of it is recovered offline with
    a wordlist in seconds — which would defeat the only purpose `--redact`
    has (review finding on #2752). The salt is random per run, so a shared
    report stays internally consistent while carrying nothing reversible.
    """
    if not enabled:
        return lambda text: text

    def redact(text: str) -> str:
        type_, sep, slug = text.partition(":")
        if not sep:
            return f"<{hashlib.blake2b(text.encode('utf-8'), key=salt, digest_size=4).hexdigest()}>"
        digest = hashlib.blake2b(slug.encode("utf-8"), key=salt, digest_size=4).hexdigest()
        return f"{type_}:<{digest}>"

    return redact


def redact_report(report: dict, *, salt: bytes) -> dict:
    """The report with every identifying string replaced.

    `--redact` used to rewrite only the console rendering, so pairing it
    with `--json` wrote every real client name into the file most likely to
    be attached to a ticket — the exact artefact the flag exists to make
    shareable. Aliases, collection ids and skipped-block keys are all
    name-bearing, so all three are covered.
    """
    hide = _redactor(True, salt)
    out = json.loads(json.dumps(report))
    for row in out.get("by_type", {}).values():
        for entry in row.get("samples", []):
            entry["aliases"] = [hide(a) for a in entry.get("aliases", [])]
            entry["collections"] = [hide(c) for c in entry.get("collections", [])]
        for block in row.get("skipped_blocks", []):
            block["key"] = hide(block.get("key", ""))
    return out


class _Graph(NamedTuple):
    """Everything the audit reads, in three queries."""

    aliases: list[Any]
    fact_counts: dict[str, int]
    proposed: dict[str, int]


def _load(conn) -> _Graph:
    aliases = conn.execute(sa.text("SELECT type, natural_key, fact_id FROM fact_aliases")).mappings().all()
    fact_counts = dict(conn.execute(sa.text("SELECT type, COUNT(*) FROM facts GROUP BY type")).all())
    proposed = dict(
        conn.execute(
            sa.text(
                "SELECT f.type, COUNT(*) FROM edges e JOIN facts f ON f.id = e.src "
                "WHERE e.type = 'possible_duplicate_of' GROUP BY f.type"
            )
        ).all()
    )
    return _Graph(aliases=list(aliases), fact_counts=fact_counts, proposed=proposed)


def _collections_for(conn, fact_ids: Sequence[str]) -> dict[str, frozenset]:
    """The collections whose evidence touches each fact — own claims plus
    the claims of every incident edge THAT IS NOT ITSELF WITHHELD, which is
    the union the read path's existence gate actually uses (see
    ``src/repositories/facts_pg.py``'s module docstring, "Endpoint
    evidence").

    The exclusion is the point, not a detail: an edge under a ``wrong`` or
    ``restricted`` correction is invalid evidence, and counting its claim
    here let it manufacture an overlap between two facts whose VALID
    evidence is disjoint — quietly suppressing a real `cross-coll`, the
    most safety-sensitive number this report produces.
    """
    if not fact_ids:
        return {}
    rows = conn.execute(
        sa.text(
            "SELECT fact_id, corpus_id FROM claims WHERE fact_id = ANY(:ids) "
            "UNION "
            "SELECT f.id, c.corpus_id FROM facts f "
            "  JOIN edges e ON (e.src = f.id OR e.dst = f.id) "
            "  JOIN claims c ON c.edge_id = e.id "
            "WHERE f.id = ANY(:ids) "
            "  AND NOT EXISTS ("
            "    SELECT 1 FROM corrections co "
            "    WHERE co.subject_kind = 'edge' AND co.subject_id = e.id "
            "      AND co.verdict IN ('wrong', 'restricted')"
            "  )"
        ),
        {"ids": list(fact_ids)},
    ).all()
    out: dict[str, set] = defaultdict(set)
    for fact_id, corpus_id in rows:
        out[fact_id].add(corpus_id)
    return {k: frozenset(v) for k, v in out.items()}


def _names_by_type(alias_rows) -> dict[str, list[Name]]:
    grouped: dict[str, list[Name]] = defaultdict(list)
    malformed = 0
    for row in alias_rows:
        # `fact_aliases.type` is authoritative: `_resolve_alias` stores
        # `declared_type or prefix_type`, so the node id's prefix can
        # disagree with it and must not drive the comparison.
        name = normalize(row["natural_key"], type=row["type"])
        if name is None:
            malformed += 1
            continue
        grouped[row["type"]].append(name)
    if malformed:
        print(f"note: {malformed} alias(es) are not <type>:<slug> and were skipped", file=sys.stderr)
    return grouped


def audit(conn, *, tiers: Sequence[str], sample: int, max_block: int) -> dict:
    loaded = _load(conn)
    alias_rows = loaded.aliases
    # Scoped PER TYPE, because `fact_aliases` is keyed on
    # `(type, natural_key)` — the same natural key can legitimately exist
    # under two types, and a single natural-key-indexed map silently kept
    # one arbitrary row, leaving the other type's whole report resolving
    # against the wrong fact.
    fact_by_key_for: dict[str, dict[str, str]] = {}
    for row in alias_rows:
        fact_by_key_for.setdefault(row["type"], {})[row["natural_key"]] = row["fact_id"]
    grouped = _names_by_type(alias_rows)
    current_rule = _current_rule()

    per_type: dict[str, dict] = {}
    for type_, names in sorted(grouped.items()):
        fact_by_key = fact_by_key_for.get(type_, {})
        pairs, skipped = candidate_pairs(names, max_block=max_block, report_skipped=True)
        clusters = cluster(names, pairs, tiers=tiers)
        summary = fact_level_summary(clusters, fact_by_key, total_facts=loaded.fact_counts.get(type_, len(names)))

        # Which clusters today's two ingest rules would never propose: no
        # pair inside the cluster fires the existing check.
        # Only a pair spanning two DIFFERENT facts counts as reached: ingest
        # proposes a `possible_duplicate_of` EDGE, and there is no such thing
        # as a self-edge, so a match between two aliases of one already-merged
        # fact cannot connect the fact still adrift (review finding on #2752).
        missed = 0
        if current_rule is not None:
            for entry in summary["members"]:
                members = entry["aliases"]
                reached = any(
                    fact_by_key.get(members[i]) != fact_by_key.get(members[j])
                    and current_rule(members[i].partition(":")[2], members[j].partition(":")[2])
                    for i in range(len(members))
                    for j in range(i + 1, len(members))
                )
                if not reached:
                    missed += 1

        fact_ids = [fid for entry in summary["members"] for fid in entry["fact_ids"]]
        collections = _collections_for(conn, fact_ids)
        # A fact with no readable evidence has an UNKNOWN collection set, not
        # a disjoint one — an empty set intersects nothing, so treating the
        # two alike would report every unevidenced cluster as a tenant-
        # crossing merge (review finding on #2752). Counted separately instead.
        cross = 0
        unknown = 0
        for entry in summary["members"]:
            sets = [collections.get(fid, frozenset()) for fid in entry["fact_ids"]]
            if any(not s_ for s_ in sets):
                unknown += 1
            # Independent of the above: one unevidenced sibling must not hide
            # a split the KNOWN facts already prove.
            known = [s_ for s_ in sets if s_]
            if any(not (a & b) for i, a in enumerate(known) for b in known[i + 1 :]):
                cross += 1

        by_tier: dict[str, int] = {}
        cumulative: list[str] = []
        for tier in [t for t in TIERS if t in set(tiers)]:
            cumulative.append(tier)
            tier_clusters = cluster(names, pairs, tiers=tuple(cumulative))
            by_tier[tier] = fact_level_summary(
                tier_clusters, fact_by_key, total_facts=loaded.fact_counts.get(type_, len(names))
            )["redundant_facts"]

        per_type[type_] = {
            "aliases": len(names),
            "facts": summary["facts"],
            "clusters": summary["clusters"],
            "redundant_facts": summary["redundant_facts"],
            "fragmentation_rate": summary["fragmentation_rate"],
            "largest_cluster": summary["largest_cluster"],
            "missed_by_current_rules": missed if current_rule is not None else None,
            "cross_collection_clusters": cross,
            "unknown_evidence_clusters": unknown,
            "already_proposed_edges": loaded.proposed.get(type_, 0),
            "redundant_facts_by_tier": by_tier,
            "skipped_blocks": [{"key": key, "size": size} for key, size in skipped],
            "samples": [
                {
                    "aliases": entry["aliases"],
                    "facts": len(entry["fact_ids"]),
                    "collections": sorted({c for fid in entry["fact_ids"] for c in collections.get(fid, ())}),
                }
                for entry in sorted(summary["members"], key=lambda e: -len(e["fact_ids"]))[:sample]
            ],
        }

    totals = {
        "facts": sum(loaded.fact_counts.values()),
        "aliases": len(alias_rows),
        "clusters": sum(t["clusters"] for t in per_type.values()),
        "redundant_facts": sum(t["redundant_facts"] for t in per_type.values()),
        "cross_collection_clusters": sum(t["cross_collection_clusters"] for t in per_type.values()),
        "unknown_evidence_clusters": sum(t["unknown_evidence_clusters"] for t in per_type.values()),
        "skipped_blocks": sum(len(t["skipped_blocks"]) for t in per_type.values()),
        "missed_by_current_rules": sum(t["missed_by_current_rules"] or 0 for t in per_type.values())
        if current_rule is not None
        else None,
        "already_proposed_edges": sum(t["already_proposed_edges"] for t in per_type.values()),
    }
    totals["fragmentation_rate"] = (totals["redundant_facts"] / totals["facts"]) if totals["facts"] else 0.0
    return {"tiers": list(tiers), "totals": totals, "by_type": per_type}


def render(report: dict, *, redact: bool, salt: bytes = b"") -> str:
    hide = _redactor(redact, salt)
    totals = report["totals"]
    lines: list[str] = []
    lines.append("Fact-graph fragmentation audit (read-only)")
    lines.append(f"tiers: {', '.join(report['tiers'])}")
    lines.append("")
    header = (
        f"{'type':<20} {'facts':>7} {'clusters':>9} {'surplus':>8} {'rate':>7} {'cross-coll':>11} {'missed-now':>11}"
    )
    lines.append(header)
    lines.append("-" * len(header))
    for type_, row in report["by_type"].items():
        missed = "-" if row["missed_by_current_rules"] is None else str(row["missed_by_current_rules"])
        lines.append(
            f"{type_:<20} {row['facts']:>7} {row['clusters']:>9} {row['redundant_facts']:>8} "
            f"{row['fragmentation_rate']:>6.1%} {row['cross_collection_clusters']:>11} {missed:>11}"
        )
    lines.append("-" * len(header))
    missed_total = "-" if totals["missed_by_current_rules"] is None else str(totals["missed_by_current_rules"])
    lines.append(
        f"{'TOTAL':<20} {totals['facts']:>7} {totals['clusters']:>9} {totals['redundant_facts']:>8} "
        f"{totals['fragmentation_rate']:>6.1%} {totals['cross_collection_clusters']:>11} {missed_total:>11}"
    )
    lines.append("")
    lines.append(f"possible_duplicate_of edges already in the graph: {totals['already_proposed_edges']}")
    if totals.get("unknown_evidence_clusters"):
        lines.append(
            f"clusters whose facts carry no readable evidence (collection unknown, not disjoint): "
            f"{totals['unknown_evidence_clusters']}"
        )
    if totals.get("skipped_blocks"):
        lines.append("")
        lines.append(
            f"INCOMPLETE: {totals['skipped_blocks']} candidate block(s) exceeded --max-block and were "
            "skipped, so the totals above are a LOWER bound. Raise --max-block to close the gap."
        )
    lines.append("")
    lines.append("surplus     = facts that would disappear if every cluster collapsed to one entity")
    lines.append("cross-coll  = clusters whose facts are evidenced by DISJOINT collections")
    lines.append("              (a wrong merge there joins two tenants' data — never auto-merge these)")
    lines.append("missed-now  = clusters today's two ingest rules would never propose")
    lines.append("              (a LOWER bound: ingest also skips a fact matching more than")
    lines.append("               _MAX_DUPLICATE_CANDIDATES_PER_FACT existing aliases, and only")
    lines.append("               scans facts at the moment they are minted)")
    lines.append("")

    for type_, row in report["by_type"].items():
        if not row["samples"]:
            continue
        lines.append(f"== {type_} — {len(row['samples'])} sampled cluster(s), largest first ==")
        for entry in row["samples"]:
            names = ", ".join(hide(a) for a in entry["aliases"])
            lines.append(f"  [{entry['facts']} facts, {len(entry['collections'])} collection(s)] {names}")
        lines.append("")
        lines.append(f"  surplus by tier (cumulative): {row['redundant_facts_by_tier']}")
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dsn", default=os.environ.get("DATABASE_URL"), help="Postgres DSN (default: $DATABASE_URL)")
    ap.add_argument("--tiers", default=",".join(TIERS), help=_TIERS_HELP)
    ap.add_argument("--sample", type=int, default=8, help="clusters to print per type (default: %(default)s)")
    ap.add_argument("--max-block", type=int, default=DEFAULT_MAX_BLOCK, help="skip blocks larger than this")
    ap.add_argument("--json", dest="json_out", help="also write the full report as JSON to this path")
    ap.add_argument("--redact", action="store_true", help="hash entity names in the output (safe to share)")
    args = ap.parse_args(argv)

    if not args.dsn:
        print("error: no DSN — pass --dsn or set DATABASE_URL", file=sys.stderr)
        return 2
    if args.sample < 0:
        print("error: --sample must be zero or more", file=sys.stderr)
        return 2
    if args.max_block < 1:
        print("error: --max-block must be at least 1", file=sys.stderr)
        return 2
    tiers = [t.strip() for t in args.tiers.split(",") if t.strip()]
    if not tiers:
        # An empty list validated cleanly and then reported no fragmentation
        # at all — a failed audit that reads exactly like a clean one.
        print(f"error: --tiers is empty; pick at least one of {list(TIERS)}", file=sys.stderr)
        return 2
    unknown = [t for t in tiers if t not in TIERS]
    if unknown:
        print(f"error: unknown tier(s) {unknown}; known tiers are {list(TIERS)}", file=sys.stderr)
        return 2

    try:
        engine = read_only_engine(args.dsn)
        with engine.connect() as conn:
            if not sa.inspect(conn).has_table("fact_aliases"):
                print("error: no fact_aliases table — this instance has no fact graph", file=sys.stderr)
                return 2
            report = audit(conn, tiers=tiers, sample=args.sample, max_block=args.max_block)
    except Exception as exc:  # noqa: BLE001 — operator-facing: a clean message, never a traceback
        print(f"error: could not run the audit: {exc}", file=sys.stderr)
        return 2

    # One salt per run: the console and the JSON agree with each other, and
    # neither is reversible outside this run.
    salt = secrets.token_bytes(16)
    print(render(report, redact=args.redact, salt=salt))
    if args.json_out:
        payload = redact_report(report, salt=salt) if args.redact else report
        problem = write_json(args.json_out, payload)
        if problem is not None:
            print(f"error: {problem}", file=sys.stderr)
            return 2
        print(f"wrote {args.json_out}" + (" (redacted)" if args.redact else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
