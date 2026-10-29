### Fixed
- **Prompts count on the day they happened.** The prompt count on the Activity
  page (the strip, the daily chart and the leaderboard) and on the Adoption
  dashboard (KPIs, user table, drill-down and both trend charts) counted a whole session's prompts
  on the day it started, so a session that started before the period showed
  its in-period tokens but none of its prompts. On Postgres a prompt now counts
  on the day of the reply that answers it, like the tokens. Uploaded sessions
  are recounted on their own after the upgrade; sessions that arrived through
  live telemetry are recounted on their next update, or all at once with
  `python scripts/backfill_usage_turn_days.py --reproject-telemetry`. Until a
  session is recounted, and for web chat sessions, prompts still count on the
  day the session started.
