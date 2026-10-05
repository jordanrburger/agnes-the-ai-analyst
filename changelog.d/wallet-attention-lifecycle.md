### Added

- Agent Wallet notices about a condition now resolve themselves when it recovers (a signed purchase that settles or is released, a balance back above the threshold, reconciliation resumed, the RPC back on the expected chain, a late Purchased Access delivery or balance recovery), recorded as "Resolved automatically" with an audit entry. A condition that returns raises a new notice instead of being swallowed by the old one.
- New Agent Wallet grant item `finance-investigate` (Agent Wallet investigator): read, export and acknowledge or resolve notices, with no spending control. `GET /api/v1/wallet/overview` and `GET /api/v1/wallet/notices` return `can_manage_notices`.
- Notices carry a plain-text `message`, a `workflow` (`condition`, `investigation`, `activity`) and `resolved_automatically`; payment alerts name the merchant when known.

### Changed

- **BREAKING**: `GET /api/v1/wallet/overview` replaces `attention` and `attention_truncated` with `action_items` and `activity_items`, each with its own truncation flag. Unresolved notices of a condition or an investigation stay in `action_items` whatever their age; informational notices (new merchant, deposit, allowance threshold, expiry) go to `activity_items` for the attention window. The `agnes admin wallet overview` output and the `wallet_overview` MCP tool follow.
- Finance Readers and investigators now receive wallet-wide notices like grant holders. Urgent-only email now covers every urgent kind, including a Purchased Access that was paid but not delivered or could not be provisioned.
- Resolved notices are no longer emailed or sent in-app, and a signed purchase's unresolved alert is timed from when it was signed.
