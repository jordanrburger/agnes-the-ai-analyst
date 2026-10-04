### Added
- **A finance workspace for the Agent Wallet.** `/wallet` is now Overview, Purchases, Purchase detail (`/wallet/purchases/<id>`), Reconciliation, Allowances, Mandates, Merchants, Notices, Settings and Access, each at its own address with filters and sort kept in the URL. A persistent header shows real or test funds, network, active or frozen and reconciliation recency; banners list live conditions (low balance, halted or delayed reconciliation, overdue settlement, unexplained outflow) and who froze the wallet, when and why. Every figure has its definition one click away and reads "Unknown" with a reason, never zero. Every control asks for a reason, shows the Remaining Exposure before and what changed after.
- **Finance Reader.** The Agent Wallet resource has a second grantable item, `finance-read` (`agnes admin grant create <group> wallet finance-read`): read and export everything, use no control, receive no notices.
- **Reconciliation by chain date.** Cash is dated by the block that moved it, with the recording time kept beside it; spend stays dated by purchase date (UTC) and the Reconciliation page bridges the two. Wallet Purchases store signed and sent times. Wallet controls (freeze, allowance, mandate revoke, merchant status, resume) record who, when and why in the record and audit.
- **New finance endpoints and tools.** `GET /api/v1/wallet/finance/purchases/{id}`, `/finance/reconciliation`, `/finance/ledger` (uncapped CSV), `/finance/exposure`, `/finance/mandates`, `PUT /finance/mandates/{id}/revocation` (required reason), `/finance/funding-users` and `/wallet/people`. MCP: `wallet_purchase`, `wallet_reconciliation`, `wallet_ledger`, `wallet_exposure`, `wallet_mandates`, `wallet_funding_users`. CLI: `agnes admin wallet purchase|reconciliation|ledger|exposure|mandates|mandate revoke|funding-users|people`.
- Purchased access has its own page at `/wallet/access`, readable by Finance Readers, with revoke asking for a reason and showing the prepaid credit at stake.
- Settings `wallet.reconciliation_stale_minutes` (default 30) and `wallet.attention_window_days` (default 7) in `/admin/server-config`; audit records for the new finance reads.
- The user guide documents every page, each figure, the three dates, Payment State against Delivery Outcome, what each containment control stops and does not stop, Finance Readers and exports.

### Changed
- **BREAKING** `GET /api/v1/wallet/overview` answers `current` (one snapshot with `as_of`), `chain` (with `observed_at`), `reconciliation` and attention items; `outstanding_usd`, `balance_usd`, `balance_error`, `signed_count`, `scan_cursor_block` and `scan_halted_reason` are gone.
- **BREAKING** `GET /api/v1/wallet/finance/purchases` returns a page (`purchases`, `next_cursor`, `last_page`, `total`, `applied_filters`, `as_of`) with cursor paging, repeatable `state`, sort and `limit` 1-200; `format=csv` streams every match with new column names.
- **BREAKING** Freezing the wallet requires a reason (`422 reason_required`); freeze, unfreeze, resume and merchant changes answer the state and Remaining Exposure before and after.
- **BREAKING** `GET /api/v1/wallet/allowances` answers each person as a `user` reference, adds usage by reservation date and who set or froze it; `PUT /api/v1/wallet/allowances/{user_id}` answers `{before, after, exposure}` and freezing needs `frozen_reason`.
- **BREAKING** `DELETE /api/v1/wallet/mandates/{id}` is for the mandate's own person only; a manager gets `403 finance_revocation_required` and uses the finance revocation route with a reason.
- **BREAKING** The `wallet_purchases` MCP tool returns a page (`next_cursor`, `last_page`, `total`, `applied_filters`, `as_of`) instead of `count`, 50 rows by default.
- **BREAKING** `agnes admin wallet freeze` requires `--reason`; `allowance set --frozen` takes `--reason`; the overview, allowance list (`{"allowances", "total", "complete"}`) and purchases output follow the new shapes; `purchases --csv` streams the uncapped export.
- The "Security" tab is gone: freeze and resume live in the header and Settings.
- A person trying to buy with the wallet is told only an agent can; chat names the wallet steps in plain words.

### Fixed
- A wallet freeze now stops a purchase's own delivery retries (`wallet_frozen`, `user_frozen`, `wallet_disabled`).

### Internal
- Postgres migration `0190_wallet_finance_controls`, the `wallet_finance` read repository, a shared UI kit, glossary terms, and a TLA+ model of the purchase protocol with a stateful concurrency test.
