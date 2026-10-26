### Changed
- **The data-querying skill (`agnes skills show agnes-data-querying`) now
  explains `--scope auto` and `server_only` tables.** Plain `agnes query`
  falls back to server-side execution when a table has no local copy, only
  `--local` fails, and `--remote` runs a BigQuery-only statement as one job
  with filters pushed down, for tables and views alike, under the scan cap. The skill also names when to run `--estimate`
  (partitioned or clustered tables, fetches above ~1 GB).

### Internal
- The root `CLAUDE.md` is now a short router for agents developing this
  repository: hard rules with their checks, and a map from each area to the
  document that owns its rules. Content that lived only there moved to
  `CONTRIBUTING.md`, `docs/CONFIGURATION.md`, `docs/architecture.md`,
  `docs/agents.md` and the dev-agent skills; a new guard,
  `tests/test_claude_md_router.py`, caps its size and checks every link.
