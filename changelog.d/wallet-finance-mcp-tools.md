### Changed
- **BREAKING** The `wallet_purchases` MCP tool now returns one page of the
  finance purchase records (`purchases`, `next_cursor`, `last_page`, `total`,
  `applied_filters`, `timezone`, `as_of`) instead of `purchases` and `count`.
  It takes `until` (exclusive), `sort`, `order` and `cursor`, accepts several
  comma-separated states, returns 50 rows by default (was 100), caps a page
  at 200 rows, and reports `total` in place of the removed `count`. The `wallet_overview`
  tool describes the overview's current shape: one snapshot of current
  figures, the live chain balance with its observation time, reconciliation
  state and live attention conditions.

### Added
- Read-only MCP tools for Agent Wallet finance, for Admins, wallet managers
  and Finance Readers: `wallet_purchase` (one purchase with its timeline),
  `wallet_reconciliation` (a period by chain date next to the current
  position), `wallet_ledger` (ledger entries, paged), `wallet_exposure`
  (Remaining Exposure of the wallet, a person, a mandate or a Merchant),
  `wallet_mandates` (Spending Mandates with usage and limits, paged) and
  `wallet_funding_users` (people to filter records by; a query under two
  characters answers `complete: false` with `reason: query_too_short`). They state dates in
  UTC, say when paging is exhausted, mark agent- and merchant-written text as
  untrusted, and cannot change any finance control.
