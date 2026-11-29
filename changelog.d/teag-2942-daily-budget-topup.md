### Added
- **An admin can give one person extra AI budget for today.** A person's page in
  People has an **AI budget today** section: what they have spent, the daily AI
  budget, and **Add extra budget**, which adds an amount for the rest of the
  current UTC day. It applies to their next chat message and the agent runs they
  start without a restart, ends at midnight UTC, and is audited. The same from
  the command line: `agnes admin user daily-budget show|set|clear`. See
  [Daily AI budget per person](/documentation/admin-guide#daily-ai-budget-per-person).
