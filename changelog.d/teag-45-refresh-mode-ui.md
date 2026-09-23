### Added
- **A Keboola `local`/materialized table's refresh behaviour is now a per-table choice, visible where it acts.** The Register wizard and the `/admin/tables` Keboola edit modal replace the free-text-only "Sync Schedule" field with a **Refresh** selector — *When the data changes in Keboola* (checked every sync cycle, downloaded only when it actually changed upstream), *On a schedule* (the existing `every 6h` / `daily 03:00` / `cron …` expression), or *Manually only* (never on the automatic sweep). Newly registered Keboola `local` tables default to *When the data changes*.
- `/admin/sync` gained **Refresh**, **Upstream changed**, **Downloaded**, and **Last checked** columns (the existing "Last sync" column is renamed **Views rebuilt**, unchanged meaning), plus a per-row **Download now** action that triggers a sync for just that table.
- `/admin/tables` shows a dismissible reminder when one or more Keboola tables still use the legacy "every sweep whether or not it changed" default, with a one-click switch to *When the data changes*.
- `GET /api/admin/registry`, `GET /api/catalog/tables`, `GET /api/v2/catalog` and `agnes catalog` now carry `refresh_mode` (and, for Keboola, `downloaded_at` / `upstream_changed_at` / `last_checked_at` / `last_check_outcome`) so the CLI, REST and MCP surfaces agree on how fresh a table's data is.

### Changed
- `PUT /api/admin/registry/{id}` accepts `sync_schedule: "on_change"` and `sync_schedule: "manual"` alongside the existing schedule-expression and empty-string forms — no schema change, same field.
