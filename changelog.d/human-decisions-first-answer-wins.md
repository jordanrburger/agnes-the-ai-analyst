### Fixed
- **An answer to an approval or question card is no longer reported as delivered when another screen answered first.**
  The first answer wins; a later one from the web, the phone or the CLI is not sent and comes back as
  `already_answered`.
- **Resending an answer after a lost response returns the first result.** The chat answer routes and the
  workflow approval and task routes accept an optional `Idempotency-Key` header: the same person resending the
  same answer with the same key gets the first result back, and the same key with a different answer is
  refused with `409 idempotency_key_reused`. For chat the server keeps this in memory, so it does not survive
  a restart; for workflows it is stored with the decision.
- **A push notification for an approval or question is removed from your iPhone once it is answered
  elsewhere, times out or is cancelled.** Each card now gets its own push notification, and Agnes sends the
  phone a silent push that removes it, also while you have the chat open. Best effort. See
  [Push notifications](/documentation/push-notifications).
