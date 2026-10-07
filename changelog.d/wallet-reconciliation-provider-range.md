### Fixed
- **Agent Wallet reconciliation no longer gets stuck behind a blockchain data
  provider that limits `eth_getLogs` ranges.** The public Base RPC refuses
  ranges over 500 blocks; once the reconciler fell more than ~17 minutes
  behind, every run failed and signed purchases stayed unconfirmed. It now
  reads the chain in windows of at most 500 blocks, halves the window when a
  provider refuses it as too large, and reports a provider whose limit is too
  small to catch up as such. Settlement still runs on the windows already read
  when a later one fails.

### Changed
- **A stalled Agent Wallet reconciliation is one plain-language item on the
  `/wallet` Overview.** It says how long payments have not been checked, how
  many signed purchases (and how much) cannot be confirmed meanwhile, why the
  last check failed, and that an administrator must restore checking; it no
  longer comes with a separate "signed but not settled" alert. Reconciliation
  counts as delayed when the last block it read is older than
  `wallet.reconciliation_stale_minutes`, not only when the job stopped running,
  and turns urgent past the new `wallet.reconciliation_urgent_minutes` (240 by
  default). `GET /api/v1/wallet/overview` (`reconciliation.checked_through`,
  `failure`, `failed_at`), `GET /api/v1/wallet/finance/reconciliation`
  (`current.checked_through`, `scan_failure`, `scan_failed_at`), the matching
  MCP tools and `agnes admin wallet overview|reconciliation` carry the new
  fields. An unresolved-purchase notice is raised only once reconciliation has
  read the chain past its alert window.
