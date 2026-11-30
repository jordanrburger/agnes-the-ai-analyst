### Added
- **The Activity center shows Claude Enterprise (seat) usage.** People who can read
  the Claude Enterprise tables see tokens and requests by product, and message and
  session counts, for the period picked on `/me/activity`. The numbers cover the rows
  the table grant and row rule allow. Claude Code is shown for reference and left out
  of the seat total. API: `GET /api/me/stats/claude-enterprise`.
