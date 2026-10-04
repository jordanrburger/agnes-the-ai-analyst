### Added
- **Agent Wallet reconciliation, ledger and exposure reports.** Three new
  read endpoints for wallet managers and Finance Readers:
  `GET /api/v1/wallet/finance/reconciliation` reconciles a period by chain
  date (opening + deposits − settled outflows − unexplained outflows +
  adjustments = closing, with entries dated only by recording time counted
  and a bridge from reservation-date spend to chain-date cash) and shows the
  current position separately, including the live chain balance with its
  observation time, the unexplained difference and how far reconciliation has
  got; `GET /api/v1/wallet/finance/ledger` lists ledger entries by chain date
  with filter-bound cursors and an uncapped CSV export from one snapshot; and
  `GET /api/v1/wallet/finance/exposure` returns the Remaining Exposure of the
  wallet, a person, a mandate or a merchant. A figure that cannot be computed
  is null, never zero.
