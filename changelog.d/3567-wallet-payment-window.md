### Changed

- Agent Wallet: the payment window follows the merchant's `maxTimeoutSeconds` (60 seconds if unset) up to an instance ceiling, `wallet.authorization_validity_seconds`, whose default rises from 120 to 900 seconds (15 minutes). An instance that set the key explicitly keeps its value. A change applies to payments signed after it. The setting must be a whole number of seconds above 0: server configuration refuses anything else, and a hand-edited invalid value stops signing with the new refusal `authorization_ceiling_invalid` instead of signing with a guessed window.
- Agent Wallet: the payment window for newly signed payments is shown on every Spending Mandate (the Spending section on Agents, the Mandates page and mandate detail on Wallet, `agnes wallet mandate list`) and in `agnes wallet status` / `wallet_status` (also without an active mandate), as `authorization_ceiling_seconds` and `authorization_ceiling_error` in the API.

### Fixed

- Agent Wallet: an identical request is refused as `duplicate_intent` for as long as an earlier identical purchase is still signed and unresolved, not only for 10 minutes, so a longer payment window cannot turn one order into two charges. A different request still goes through at once.
- Agent Wallet: every send of a signed payment, the first one included, now checks the mandate (revoked or expired), the merchant (a block on any row of its origin), the agent run (cancelled) and the wallet and allowance first. A refused send keeps the purchase signed and outstanding until the chain settles it or confirms it unused; recovering a settled access result is not affected.
- Agent Wallet: the `purchase.unresolved` notice no longer fires while a purchase is still inside its own payment window.
