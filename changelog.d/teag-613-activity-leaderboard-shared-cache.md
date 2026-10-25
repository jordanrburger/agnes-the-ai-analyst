### Fixed
- **Opening the Activity center no longer waits for the leaderboard to be recomputed.** The leaderboard's
  per-person rows are now kept in the coordination store, so every app process shares one copy when
  `coordination.backend` is `redis`. A view of rows older than 10 minutes, or from the previous day, shows
  them at once and starts one background refresh. Only a view with nothing cached for that period (a new
  instance, or a day without views) computes them while you wait. That computation is also about twice as
  fast: the activity read no longer has Postgres JIT-compile it, and the planner no longer expects millions
  of day rows from sessions without turn data.
