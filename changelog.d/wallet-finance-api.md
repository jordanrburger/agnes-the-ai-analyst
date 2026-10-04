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
