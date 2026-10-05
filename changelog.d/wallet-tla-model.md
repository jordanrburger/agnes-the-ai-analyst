### Fixed
- **A wallet freeze now stops a purchase's own delivery retries.** When a
  freeze, a user freeze or the `wallet` switch going off landed while a
  purchase was still delivering its signed payment, the purchase kept
  re-sending it to the merchant up to its attempt limit. It now re-checks
  before every further attempt, stops, and names why (`wallet_frozen`,
  `user_frozen`, `wallet_disabled`); only the attempt already on its way
  finishes.

### Internal
- TLA+ model of the Agent Wallet purchase protocol (`formal/wallet/`, checked
  by the `formal-models` workflow) and a Hypothesis stateful concurrency test
  against the real wallet service on Postgres. See
  `docs/wallet-formal-model.md`.
