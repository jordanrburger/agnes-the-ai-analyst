### Fixed
- **The Tokens view, every cost figure and the Adoption dashboard now agree with
  the Activity strip and leaderboard.** They all read one set of tokens: on
  Postgres a session counts on the days it has turns and is priced per day and
  per model; a session whose turns do not account for its summary, and every
  session on DuckDB, counts on its start day at its main model. A session that
  started before the period shows its in-period tokens in the Tokens view too,
  the leaderboard and the drill-down price a user the same way, and the
  instance-wide cost is the sum of everyone's cost (on DuckDB it is now a
  number instead of empty). Heaviest sessions in the Tokens view list the same
  sessions as the Sessions view (started or ended in the period).
- **Adoption windows are calendar days.** The windows open at midnight UTC,
  like the rest of the usage pages: the 24h pill is now Today (UTC), and 7d and
  30d are the last 7 and 30 calendar days. Sessions, hours and prompts still
  count by session start.
