### Added
- **`agnes watch`** polls `GET /api/catalog/tables` on a 10s interval and
  prints a notification when a table's sync completes — a polling re-scope
  of #412 (no persisted notifications backlog exists yet, so a WebSocket
  push channel could never let a client catch up on missed events anyway).
  Supports `--once` for a single poll-and-print, and `--json` for raw
  per-tick output.
- `GET /api/catalog/tables` now reports `last_sync` and `last_sync_status`
  per table (`"ok" | "error" | "skipped" | "pending"`), sourced from the
  same batched `sync_state` read the admin registry endpoint already uses.
