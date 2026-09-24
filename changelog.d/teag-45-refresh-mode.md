### Added
- **A Keboola `local`/`materialized` table's refresh behaviour is now a per-table choice, visible where it acts.** The Register wizard and the `/admin/tables` Keboola edit modal replace the free-text-only "Sync Schedule" field with a **Refresh** selector — *When the data changes in Keboola* (checked every sync cycle, downloaded only when it actually changed upstream), *On a schedule* (the existing `every 6h` / `daily 03:00` / `cron …` expression; an empty expression is refused), or *Manually only* (never on the automatic sweep). Newly registered Keboola tables default to *When the data changes*.
- `/admin/sync` gained **Refresh**, **Upstream changed**, **Downloaded**, and **Last checked** columns (the existing "Last sync" column is renamed **Views rebuilt**, unchanged meaning), plus a per-row **Download now** action that triggers a sync for just that table.
- `/admin/tables` shows a dismissible reminder when one or more Keboola tables still use the legacy "every sweep whether or not it changed" default, with a one-click switch to *When the data changes*.
- `GET /api/admin/registry`, `GET /api/catalog/tables`, `GET /api/v2/catalog` and `agnes catalog` now carry `refresh_mode` (and, for Keboola, `downloaded_at` / `upstream_changed_at`; the admin registry also `last_checked_at` / `last_check_outcome` and `effective_sync_schedule`) so the CLI, REST and MCP surfaces agree on how fresh a table's data is. A materialized table with no stored schedule is labelled by the cadence it actually runs on (the hourly default), a `remote` table as `remote`.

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
  on the start of the row's own last export; a bucket whose Storage listing
  failed leaves its rows unstamped rather than showing a check that never
  happened.
- `PUT /api/admin/registry/{id}` accepts `sync_schedule: "on_change"` and `sync_schedule: "manual"` alongside the existing schedule-expression and empty-string forms — no schema change, same field.

### Removed
- **BREAKING** The global switch `keboola_skip_unchanged`
  (`data_source.keboola.skip_unchanged` / `AGNES_KEBOOLA_SKIP_UNCHANGED`,
  introduced in 1.3.0) is gone: skipping unchanged Keboola tables is now the
  per-table `on_change` refresh mode above, so a `daily 03:00` table is never
  silently held back by an instance-wide setting again. A leftover
  `skip_unchanged` key in `instance.yaml` or the environment is ignored;
  switch the tables that should skip to *When the data changes*.
