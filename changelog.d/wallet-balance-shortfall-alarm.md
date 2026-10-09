### Added
- **Agent Wallet raises a Balance Shortfall when the wallet holds less USDC on chain than Agnes can account for.**
  The check reads the chain balance at one recent block, then the ledger, and compares it with the ledger balance
  minus every signed Wallet Purchase. It runs first in every reconciliation run, so it fires while the event scan
  is stuck, failed or halted. It appears as an urgent item in Needs action on `/wallet` (and in
  `agnes admin wallet overview`), as a durable notice that is updated rather than re-sent while the deficit lasts, and
  resolves itself once the deficit is accounted for. A balance that cannot be read or a block older than the
  reconciliation cursor gives no verdict and never clears an open incident. It is a lower bound, not an attribution
  of loss. `GET /api/v1/wallet/overview` gains `balance_check`.
