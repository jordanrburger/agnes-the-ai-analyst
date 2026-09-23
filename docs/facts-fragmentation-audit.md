# Fact-graph fragmentation audit

A read-only report on how many nodes in an instance's fact graph are
duplicates of each other. Run it before deciding whether entity resolution
needs work — and again afterwards to show that it did.

## The problem it measures

A node's identity is a deterministic slug, `<type>:<kebab-slug>`, and
merging is exact string equality on it. That property is load-bearing: it is
what makes an upsert an idempotent merge, so re-running extraction converges
instead of duplicating. The cost is that *any* difference in how a document
names something mints a new node. "Acme Corp", "Acme Corporation" and
"ACME" are three clients.

Nothing downstream notices. Traversal, facets, type-map counts and every
aggregate answer are computed over the split, and they come back looking
fine — one client's history silently arrives in pieces.

## What it reports

Per node type, and in total:

| Column | Meaning |
|---|---|
| `facts` | nodes of that type |
| `clusters` | groups of nodes that look like one entity |
| `surplus` | nodes that would disappear if each cluster collapsed to one — **the headline number** |
| `rate` | surplus ÷ facts |
| `cross-coll` | clusters whose nodes are evidenced by **disjoint collections** |
| `missed-now` | clusters today's two ingest-side rules would never propose |

`cross-coll` is the one to read first when anyone proposes automatic
merging. A cluster whose two nodes draw their evidence from collections
that do not overlap is a cluster where a wrong merge joins two tenants'
data together. Under this codebase's access model that is a confidentiality
failure, not a quality one.

`missed-now` is the only part a new resolver would have to earn. The ingest
path already proposes `possible_duplicate_of` edges from two narrow rules
(a strict token prefix, and a single-token typo); clusters those rules
already reach are not an argument for building anything.

Aliases that already point at the **same** fact are not counted. That is
the shape a completed `merge_facts` leaves behind, and counting it would
make the graph look worse every time somebody repaired it.

## Running it

```bash
DATABASE_URL=postgresql://... python scripts/facts_fragmentation_report.py
```

```bash
python scripts/facts_fragmentation_report.py --dsn postgresql://... --json report.json --redact
```

It is safe against a live instance: the session is opened with
`default_transaction_read_only`, so a bug in the tool cannot write to the
graph. Exit code `0` means the audit ran, `2` means it could not (no DSN,
unreachable database, or an instance with no fact graph).

**`--redact` before sharing.** The sampled names are real client, person and
engagement names. `--redact` replaces each with a short stable hash, keeping
the cluster readable without carrying the names out of the instance.

## Similarity tiers

`--tiers` selects which rules may join a cluster, strongest first. All are
on by default, which makes the headline an honest upper bound rather than a
flattering one.

| Tier | Fires on | Trust |
|---|---|---|
| `exact_core` | equal once generic corporate/legal tokens are dropped (`acme-corp` / `acme-corporation` / `acme`) | high |
| `typo` | one character apart (`corundum-foods` / `corundum-food`) | high |
| `acronym` | a 3+ letter initialism (`ofg` / `osprey-fulfillment-group`) | medium |
| `subset` | one name's tokens are a proper subset of the other's (`acme` / `acme-industrial`) | **low** — equally the shape of a parent and its division |
| `fuzzy` | half or more tokens shared | lowest |

Read `surplus by tier` in the per-type detail before trusting the headline:
on synthetic names with no planted duplicates at all, `subset` alone
produced over fourteen thousand candidate pairs, against two for
`exact_core`. If most of a type's surplus appears only once `subset` is
included, the real figure is closer to the `exact_core` line.

Two names that merely share a leading word (`acme-east` / `acme-west`)
match at no tier. That pair is the reason automatic merging is dangerous,
so it is the case the rules are tuned against.

## Related

- [`superpowers/specs/2026-08-27-fact-graph-over-collections-design.md`](superpowers/specs/2026-08-27-fact-graph-over-collections-design.md) — the fact graph's design, incl. §5 alias visibility
- [`leak-matrix.md`](leak-matrix.md) — the other read-only sweep run against a live instance
