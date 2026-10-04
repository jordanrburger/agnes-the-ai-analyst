### Added
- **A finance workspace for the Agent Wallet.** `/wallet` is now Overview, Purchases, Purchase detail (`/wallet/purchases/<id>`), Reconciliation, Allowances, Mandates, Merchants, Notices, Settings and Access, each at its own address with filters and sort kept in the URL. A persistent header shows real or test funds, network, active or frozen and reconciliation recency; banners list live conditions (low balance, halted or delayed reconciliation, overdue settlement, unexplained outflow) and who froze the wallet, when and why. Every figure has its definition one click away and reads "Unknown" with a reason, never zero. Every control asks for a reason, shows the Remaining Exposure before and what changed after.
- **Finance Reader.** The Agent Wallet resource has a second grantable item, `finance-read` (`agnes admin grant create <group> wallet finance-read`): read and export everything, use no control, receive no notices.
- **Reconciliation by chain date.** Cash is dated by the block that moved it, with the recording time kept beside it; spend stays dated by purchase date (UTC) and the Reconciliation page bridges the two. Wallet Purchases store signed and sent times. Wallet controls (freeze, allowance, mandate revoke, merchant status, resume) record who, when and why in the record and audit.
- **New finance endpoints and tools.** `GET /api/v1/wallet/finance/purchases/{id}`, `/finance/reconciliation`, `/finance/ledger` (uncapped CSV), `/finance/exposure`, `/finance/mandates`, `PUT /finance/mandates/{id}/revocation` (required reason), `/finance/funding-users` and `/wallet/people`. MCP: `wallet_purchase`, `wallet_reconciliation`, `wallet_ledger`, `wallet_exposure`, `wallet_mandates`, `wallet_funding_users`. CLI: `agnes admin wallet purchase|reconciliation|ledger|exposure|mandates|mandate revoke|funding-users|people`.
- Purchased access has its own page at `/wallet/access`, readable by Finance Readers, with revoke asking for a reason and showing the prepaid credit at stake.
- Settings `wallet.reconciliation_stale_minutes` (default 30) and `wallet.attention_window_days` (default 7) in `/admin/server-config`; audit records for the new finance reads.
- Every section and purchase opens directly from a link or a bookmark; a purchase that does not exist answers 404. When reconciliation is halted, the banner links to the resume form in `/wallet/settings`, which asks for an optional reason. `PUT /api/v1/wallet/allowances/{user_id}` and `PUT /api/v1/wallet/finance/mandates/{mandate_id}/revocation` return `exposure_before` next to `exposure`.
- Wallet tables stay usable on a normal screen: row actions stay pinned to the right while a wide table scrolls, a long merchant address wraps, and the current section and a deleted person or agent are readable at WCAG AA contrast.
- The user guide documents every page, each figure, the three dates, Payment State against Delivery Outcome, what each containment control stops and does not stop, Finance Readers and exports.

### Changed
- `GET /api/v1/wallet/overview` answers `current` (one snapshot with `as_of`), `chain` (with `observed_at`), `reconciliation` and attention items; `outstanding_usd`, `balance_usd`, `balance_error`, `signed_count`, `scan_cursor_block` and `scan_halted_reason` are gone.
- `GET /api/v1/wallet/finance/purchases` returns a page (`purchases`, `next_cursor`, `last_page`, `total`, `applied_filters`, `as_of`) with cursor paging, repeatable `state`, sort and `limit` 1-200; `format=csv` streams every match with new column names.
- Freezing the wallet requires a reason (`422 reason_required`); freeze, unfreeze, resume and merchant changes answer the state and Remaining Exposure before and after.
- `GET /api/v1/wallet/allowances` answers each person as a `user` reference, adds usage by reservation date and who set or froze it; `PUT /api/v1/wallet/allowances/{user_id}` answers `{before, after, exposure}` and freezing needs `frozen_reason`.
- `DELETE /api/v1/wallet/mandates/{id}` is for the mandate's own person only; a manager gets `403 finance_revocation_required` and uses the finance revocation route with a reason.
- The `wallet_purchases` MCP tool returns a page (`next_cursor`, `last_page`, `total`, `applied_filters`, `as_of`) instead of `count`, 50 rows by default.
- `agnes admin wallet freeze` requires `--reason`; `allowance set --frozen` takes `--reason`; the overview, allowance list (`{"allowances", "total", "complete"}`) and purchases output follow the new shapes; `purchases --csv` streams the uncapped export.
- The "Security" tab is gone: freeze and resume live in the header and Settings.
- `GET /api/v1/wallet/merchants` answers each Merchant's reserved-or-signed amount as `pending_usd` (was `outstanding_usd`).
- Allowance and mandate control results carry `after_is_current`, like wallet and merchant results; `GET /api/v1/wallet/finance/mandates` takes `mandate_id` (`agnes admin wallet mandates --mandate`, MCP `wallet_mandates`), so a mandate link loads that one mandate.
- Reconciliation and ledger read a period bound without an offset as UTC, as purchases already did, instead of answering `422 invalid_period`.
- Revoking a Purchased Access is audited like every other wallet control: who, the reason, and the state before and after.
- Finance Readers can read one Purchased Access's usage (`GET /api/v1/wallet/access/{id}/usage`, `agnes wallet access usage`, MCP `wallet_access_usage`).
- `agnes wallet mandate revoke` takes `--reason`; revoking someone else's mandate points at `agnes admin wallet mandate revoke --reason`.
- Balances, pending amounts, period reports and the ledger include every generation of a wallet re-imported at the same address and network, so a re-imported key keeps its funded history.
- A Finance Reader's halted-reconciliation banner offers "Open reconciliation settings", and the Mandates page refreshes each mandate's limits as soon as the wallet is frozen or unfrozen.

### Internal
- Postgres migration `0192_wallet_finance_controls`, the `wallet_finance` read repository, a shared UI kit, and glossary terms.
