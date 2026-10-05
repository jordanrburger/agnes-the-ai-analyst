### Added
- **Freeze a person without touching their limits.** `PUT /api/v1/wallet/allowances/{user_id}/freeze` (`agnes admin wallet allowance freeze|unfreeze`) changes only the freeze, so limits someone else just set are kept; Allowances and purchase detail use it. An allowance edit sends the `updated_at` it started from as `expected_updated_at` and a stale one is refused with `409 allowance_changed`.
- Settings `wallet.export_max_concurrent` (default 4) and `wallet.export_timeout_seconds` (default 120) in `/admin/server-config`: an export over the cap is refused with `429 export_busy`, and an export stalled on a database read or a download is cut off and its connection released.

### Changed
- **BREAKING** `GET /api/v1/wallet/finance/reconciliation` renames `current.unexplained_difference_usd` to `unreconciled_difference_usd`; it is null with `unreconciled_difference_unknown_reason` while reconciliation is not current. The Reconciliation page, `agnes admin wallet reconciliation` and MCP `wallet_reconciliation` follow, and a difference while purchases are pending reads as movements not processed yet rather than a warning.
- `period.complete` is true only once the period has ended and reconciliation has read the chain through its end; `period.reconciled_through` says how far it has read. A period with no earlier ledger entries says so instead of showing an unknown opening balance.
- Resuming reconciliation, narrowing or unlocking a Purchased Access's sharing and reprovisioning it each need a reason (`422 reason_required`, `--reason` on the CLI) and are audited with the state before and after; the Settings page resumes through the same confirmation as unfreezing.
- Every wallet control writes its audit record in the same transaction as the change; when the record cannot be written the change is rolled back (`503 control_audit_failed`).
- Merchant amounts and counts are read from one snapshot; purchase detail reports an expired mandate as expired; the wallet header offers Freeze or Unfreeze only for an active or frozen wallet; the ledger page says it is a live view and the CSV export is the complete record.

### Fixed
- Listing every mandate and the owner revoke check re-sync a person's Google groups on a denied grant check, like every other grant check.
- Freezing the wallet without a live wallet no longer touches any wallet row before answering `404 wallet_not_provisioned`.

### Internal
- Postgres migration `0194_wallet_scan_cursor_time` records the block time reconciliation has read through.
