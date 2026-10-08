### Added
- **Measure how fragmented a fact graph actually is, before anyone rebuilds
  entity resolution.** Node identity is a deterministic slug and merging is
  exact string equality on it, so "Acme Corp", "Acme Corporation" and "ACME"
  are three nodes and every aggregate over them is quietly wrong.
  `scripts/facts_fragmentation_report.py` reports, per node type, how many
  facts are surplus (would disappear if each near-duplicate cluster collapsed
  to one entity), how many clusters today's two ingest-side rules would never
  propose, and how many clusters span DISJOINT collections — the ones where a
  wrong merge would join two tenants' data rather than merely lower quality.
  Strictly read-only (the connection is opened with
  `default_transaction_read_only` as a startup option), safe against a live
  instance, and `--redact` replaces every entity name, collection id and
  block key with a per-run keyed digest — in the console output and in
  `--json` alike — so the report can leave the instance's operators without
  carrying anything reversible. The similarity rules live in a new pure
  `src/facts/resolution.py` — no database, no network — so an audit's number
  and any future candidate proposal can never come from two different
  definitions of "these look like one entity".
