### Added
- **Claude Enterprise (seat) usage on the leaderboard.** When the Activity center
  leaderboard is on and a person can read more than their own seat, `/me/activity`
  adds a seat leaderboard (the top 10 people by tokens outside Claude Code, with
  Claude Code for reference) and seat totals by team, so seat usage is visible per
  person and team like session telemetry. API: `usage.leaderboard` on
  `GET /api/me/stats/claude-enterprise`.
