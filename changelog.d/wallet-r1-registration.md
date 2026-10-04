### Added
- **Two Agent Wallet settings in `/admin/server-config`.**
  `wallet.reconciliation_stale_minutes` (default 30) sets how long after the
  last chain check reconciliation counts as delayed, and
  `wallet.attention_window_days` (default 7) sets how many days of unexplained
  outflows the wallet overview keeps flagging. Both are read on every request.
- **Audit records for the new Agent Wallet finance reads.** Reading a single
  purchase, the reconciliation, the ledger, the Remaining Exposure, the
  finance mandate list and either people search is now recorded in the audit
  log, through REST or MCP. A manager's mandate revocation is recorded as
  `wallet.mandate.revoke`.
