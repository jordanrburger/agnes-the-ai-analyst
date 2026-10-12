### Fixed
- **A schedule that missed its run now says "Late" and when it was due.**
  When a daily or cron schedule's run time passed without the run starting,
  Schedules kept showing it as due now, which read as a run about to start.
  It now reads "Late · <the time it was due>". "Due now" appears only within
  five minutes of the due time, and "After this run" while an earlier run is
  still going. The agent schedules API and MCP tool report the missed due
  time as `next_run_at`.
