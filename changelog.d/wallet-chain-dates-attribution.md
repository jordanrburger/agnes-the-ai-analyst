### Changed
- **Agent Wallet cash is now dated by the block that moved it.** Top-ups,
  settlements and unexplained outflows recorded by reconciliation take their
  ledger date from the chain block's time and keep the time Agnes recorded
  them beside it, so a payment settled during a reconciliation outage lands on
  the day it happened on chain. Ledger entries written before this change keep
  their recording time and are marked as such. Wallet Purchases now store when
  they were signed and first and last sent to the Merchant; older purchases
  show those times as not recorded.
- **Agent Wallet controls record who, when and why.** Freezing or unfreezing
  the wallet, setting or freezing a Spending Allowance, revoking a Spending
  Mandate, changing a Merchant's status and resuming reconciliation now
  store who made the change and when, and their audit entries carry the state
  before and after and the reason. The owner's revoke
  (`DELETE /api/v1/wallet/mandates/{id}`) accepts an optional `reason`.
