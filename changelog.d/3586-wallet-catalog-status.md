### Added
- **Wallet discover names the instance and warns on a stale catalog.**
  `agnes wallet discover` now starts with the server it searched, and prints a
  warning on stderr when the instance's copy of the x402 catalog has not been
  refreshed for more than twice its refresh interval. `GET /api/v1/wallet/services`
  (and the MCP `wallet_discover` tool) carries the same signal as
  `catalog_stale` and `catalog_refresh_interval_seconds`; `--json` is unchanged
  apart from those two keys.
- **Admins can see and refresh the wallet catalog.** `GET /api/admin/wallet/catalog`
  reports the last successful and failed refresh, the last error, the listing
  count and whether the copy is stale; `POST /api/admin/wallet/catalog/refresh`
  queues a refresh now (joining one already queued). CLI: `agnes admin wallet
  catalog status|refresh`; MCP: `wallet_catalog_status`, `wallet_catalog_refresh`.
  Postgres only.
