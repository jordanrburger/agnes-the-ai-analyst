### Fixed
- **The Activity center counts a long session on every day it was used.**
  The "Your activity" strip, its daily chart, the milestones and the
  leaderboard now place a session's active days and tokens by the time of each
  turn, so a session reused over many days counts on each of those days, and
  merging a full transcript into a session no longer moves its in-window
  tokens out of the period. Prompt counts stay keyed on the day a session
  started. On DuckDB app-state a session counts on every day from its start to
  its end. The Sessions view's period now lists every session active in it,
  not only the ones that started in it.
