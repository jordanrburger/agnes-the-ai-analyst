### Fixed

- Agent Wallet: a purchase released because the wallet's chain endpoint could not be reached is now recorded as `chain_unavailable`, the same code the first response returned, so a same-key retry answers `purchase_released (chain_unavailable)` instead of `(signing_unavailable)`. `signing_unavailable` now means only a signing-key mismatch.
- Agent Wallet: the retry guidance in `agnes wallet buy --help`, the chat agent's purchase tools and the MCP `wallet_paid_fetch` and `wallet_buy_access` tools now names its one exception: a confirmed `purchase_released` refusal (for `wallet_buy_access`, a same-key retry whose `purchase_state` is `released`) means the purchase was released before payment, so a new idempotency key is safe; never after an ambiguous failure.
