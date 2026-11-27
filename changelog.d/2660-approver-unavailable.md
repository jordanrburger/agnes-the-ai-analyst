### Fixed
- **An approving agent on a thinking model answers again instead of failing.** The approver check now runs with
  thinking off and room for 600 output tokens; on Claude Haiku 5.5 the thinking used up the earlier 300 and the
  answer was cut off (`LLMTruncatedError`), so every agent approval failed.
- **An approving agent that cannot answer no longer reads as a refusal.** Nothing is sent and the run waits; the run
  page, the approval page and the Inbox say "The approving agent … could not answer because of an error", and the
  workflow's owner or an active deputy picks **Try again** or **Hand to a person** (the next person stage, otherwise
  the escalation person or the owner). See [workflows](/documentation/workflows).
