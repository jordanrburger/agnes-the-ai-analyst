### Changed
- **Skipping unchanged Keboola tables on the scheduled sync is now a per-table
  choice, not a global switch.** An admin sets a table's `sync_schedule` to
  `on_change` to get the Storage-freshness check (ask `lastImportDate` /
  `lastChangeDate` before downloading, skip when nothing moved); any other
  schedule (`daily 03:00`, `every 5m`, `cron ...`, or empty) downloads
  whenever due, exactly as before the check existed — a `daily 03:00` table
  now reliably means "download at 03:00" again. A new `manual` schedule opts
  a table out of the cadence sweep entirely; only an explicit
  `POST /api/sync/trigger` with `tables=[...]` extracts it. The
  per-table freshness sidecar (`extracts/keboola/change_detection.json`) now
  also records when each `on_change` table was last checked and what
  upstream reported — the source of the *Upstream changed* / *Last checked*
  columns on `/admin/sync`. The check covers `query_mode='materialized'`
  Keboola rows too (the wizard's default *Whole table* registration), keyed
  on the row's own last export time; a bucket whose Storage listing failed
  leaves its rows unstamped rather than showing a check that never happened.

### Removed
- **BREAKING** The global switch `keboola_skip_unchanged`
  (`data_source.keboola.skip_unchanged` / `AGNES_KEBOOLA_SKIP_UNCHANGED`,
  introduced in 1.3.0) is gone: skipping unchanged Keboola tables is now the
  per-table `on_change` refresh mode above, so a `daily 03:00` table is never
  silently held back by an instance-wide setting again. A leftover
  `skip_unchanged` key in `instance.yaml` or the environment is ignored;
  switch the tables that should skip to *When the data changes*.
