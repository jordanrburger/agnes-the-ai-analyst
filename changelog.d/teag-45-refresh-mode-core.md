### Changed
- **Skipping unchanged Keboola tables on the scheduled sync is now a per-table
  choice, not a global switch.** An admin sets a table's `sync_schedule` to
  `on_change` to get the Storage-freshness check (ask `lastImportDate` /
  `lastChangeDate` before downloading, skip when nothing moved); any other
  schedule (`daily 03:00`, `every 5m`, `cron ...`, or empty) downloads
  whenever due, exactly as before the check existed — a `daily 03:00` table
  now reliably means "download at 03:00" again. A new `manual` schedule opts
  a table out of the cadence sweep entirely; only an explicit
  `POST /api/sync/trigger` with `tables=[...]` extracts it. The global switch
  `keboola_skip_unchanged` (`data_source.keboola.skip_unchanged` /
  `AGNES_KEBOOLA_SKIP_UNCHANGED`) is removed — it shipped only hours earlier
  and never reached a release, so there is nothing to migrate off of. The
  per-table freshness sidecar (`extracts/keboola/change_detection.json`) now
  also records when each `on_change` table was last checked and what
  upstream reported — the source of the *Upstream changed* / *Last checked*
  columns on `/admin/sync`. The check covers `query_mode='materialized'`
  Keboola rows too (the wizard's default *Whole table* registration), keyed
  on the row's own last export time; a bucket whose Storage listing failed
  leaves its rows unstamped rather than showing a check that never happened.
