### Changed
- **Claude Enterprise (seat) usage counts on the Activity center leaderboard.** A person's seat tokens outside Claude
  Code are added to their session-telemetry tokens (Claude Code is not counted twice), a person with seat data carries a
  "Claude Enterprise" badge with their seat tokens shown under the total, and the team totals include them. There is no
  separate seat leaderboard or seat team table, and `GET /api/me/stats/claude-enterprise` has no `usage.leaderboard`.
  It applies only when the reader may read more than their own seat row (the table grant and row rule of the Claude
  Enterprise usage table), so instances without the seat tables, and readers who see only their own seat, keep the
  leaderboard as it was.
