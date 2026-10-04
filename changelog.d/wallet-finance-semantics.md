### Internal
- **Agent Wallet finance semantics.** Attention items are now either a Live
  Condition computed from the wallet's current state (low balance, halted or
  delayed reconciliation, unexplained outflow, overdue settlement) or a
  persisted Wallet Notice, and both carry a stable incident key so notices group
  under the condition they belong to. A purchase's Delivery Outcome is derived
  only from whether and how the Merchant answered, never reported as
  "success", and paging cursors are bound to their sort, order and filters and
  refused when malformed. No endpoint uses them yet.
