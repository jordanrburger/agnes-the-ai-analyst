### Fixed
- **A guest knows their form answers were really saved.** On the guest reader
  of an artifact with form responses on, the bar says "Answers not confirmed
  as sent yet" after the confirmation window opens and "Answers sent" once
  every kept answer was saved; an answer changed afterwards counts as unsent
  again, and the leave warning follows that. The same holds on another device
  or after the tab was closed. Pressing Save twice or retrying after a lost
  connection saves the answer once, and an answer for a version that is no
  longer available is refused instead of landing on the latest version. Opening
  the confirmation window no longer counts as sending. See
  /documentation/artifact-guests.

### Added
- **Server config: `artifacts.limits.response_receipt_retention_days`.** How
  many days the receipt of a saved form answer is kept (default 90). Within
  it a resent answer is saved once and its fields count as sent.
