### Changed
- **The Activity center leaderboard ranks Claude Enterprise seat usage with each person's other usage.** A person's seat
  tokens outside Claude Code are added to their session-telemetry tokens (Claude Code is not counted twice), a person
  with seat data carries a "Claude Enterprise" badge and an "Of which Claude Enterprise" column, and the team totals
  include it. It applies only when the reader may read more than their own seat row (the table grant and row rule of
  the Claude Enterprise usage table), so instances without the seat tables, and readers who see only their own seat,
  keep the leaderboard as it was.
