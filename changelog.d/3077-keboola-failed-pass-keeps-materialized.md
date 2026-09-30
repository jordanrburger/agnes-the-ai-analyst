### Fixed
- **One bad Keboola `local` table no longer takes every materialized table and
  the whole `data-refresh` job down with it.** A full extractor pass rebuilt
  the source's `extract.duckdb` from scratch and dropped the `_meta` row and
  view of every materialized table, even when the pass itself failed; the
  materialized tables then ran on the filesystem-fallback until the next
  materialize (#3077). A full pass now carries those rows over, and a pass
  that extracted nothing keeps the previous file. The failure is still
  reported: the job stays red until the table is fixed or unregistered.
- **The filesystem-fallback is no longer recorded as an ordinary `ok` sync.**
  The table stays `ok` in `sync_state` (its data is served), but its
  `sync_history` row now carries status `fallback` and says why, so the
  activity and admin sync-health counters show it instead of hiding it.

### Added
- **Registering a Keboola `local`/`remote` table checks that the Storage table
  exists.** A missing table is refused with a 422 naming it, from both
  `register-table` and its `--dry-run` precheck. If Keboola cannot be reached,
  the table still registers and the response carries a `warnings` entry.
- **One `Materialized <table>: N rows, M bytes` log line per successful
  materialize**, so a table's freshness can be proven from the logs.
