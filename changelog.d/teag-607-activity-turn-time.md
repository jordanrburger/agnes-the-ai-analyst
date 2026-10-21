### Fixed
- **The Activity center counts a long session on every day it was used.**
  Active days, sessions, tokens and the daily charts (the strip, the
  milestones, the leaderboard and the Tokens view) now place a session's work
  by the time of each turn, so a session reused over many days counts on each
  of those days, and merging a full transcript into a session no longer moves
  its in-window tokens out of the period. Prompt counts stay keyed on the day
  a session started. On DuckDB app-state a session counts on every day from
  its start to its end. The Sessions view's period now lists every session
  active in it, not only the ones that started in it.
