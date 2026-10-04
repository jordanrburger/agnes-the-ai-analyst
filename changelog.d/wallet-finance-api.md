### Changed
- **BREAKING** `GET /api/v1/wallet/overview` now reads the ledger balance,
  pending, signed and available-to-spend figures from one snapshot under
  `current` (with `as_of`), reports the live chain balance separately under
  `chain` with its own `observed_at`, groups reconciliation state under
  `reconciliation`, names who last changed the wallet's status and why, lists
  what needs attention, and says whether the caller may use the controls.
  `outstanding_usd`, `balance_usd`, `balance_error`, `signed_count`,
  `scan_cursor_block` and `scan_halted_reason` are gone from the top level.
  Available to spend is null, never zero, while the ledger has no entries.
  Finance readers (the `finance-read` Agent Wallet grant) can read it.
- **BREAKING** `GET /api/v1/wallet/finance/purchases` now returns a page
  (`purchases`, `next_cursor`, `last_page`, `total`, `applied_filters`,
  `as_of`) instead of a bare list. Pages are keyset-paged with a cursor bound
  to the filters and sort (`422 invalid_cursor` when reused under other ones),
  `limit` is 1-200, `state` may repeat, and rows can be sorted by reservation
  date or amount. Each row names the funding user, agent and Merchant by
  their current name with a stable id (a deleted one is marked deleted) and
  carries a payment state and a delivery outcome. `format=csv` now streams
  every matching purchase from one snapshot with no row cap, adds the
  filters and the snapshot time to every row and to `X-Export-As-Of`, and
  uses new column names.
- **BREAKING** Freezing the Agent Wallet now requires a reason
  (`POST /api/v1/wallet/freeze` with `{"reason": ...}`, `422 reason_required`
  without one); unfreezing and resuming reconciliation accept an optional
  one. These controls and `PATCH /api/v1/wallet/merchants/{merchant_id}` now
  return the state before and after the change and the Remaining Exposure
  (reserved and signed, not yet settled) before and after, instead of the
  bare wallet or Merchant. Each exposure figure carries its own `as_of`, and
  `after_is_current` is false when the wallet or Merchant changed again
  before the answer was assembled. A reason longer than 500 characters is
  refused with `422 reason_too_long`; a reason given when setting or resetting
  a Merchant's limits is kept in the audit record.
- `GET /api/v1/wallet/merchants` adds purchase counts, the first agent that
  met the Merchant and who last changed its status; `GET /api/v1/wallet/notices`
  adds each notice's severity, the incident it belongs to and a link to the
  related Wallet Purchase. Both, like the purchase records, are readable with
  the `finance-read` grant.

### Added
- `GET /api/v1/wallet/finance/purchases/{purchase_id}`: one Wallet Purchase
  with its lifecycle timeline (a time that was not recorded is null, never
  guessed), settlement with a block-explorer link, delivery outcome and
  whether the Merchant's answer was kept, and technical details.
