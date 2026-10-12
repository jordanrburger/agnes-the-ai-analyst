### Fixed
- **A schedule that missed its run now says "Late" and when it was due.**
  When a daily or cron schedule's run time passed without the run starting,
  Schedules showed "now" as its next run indefinitely, which read as a run
  about to start. It now reads "Late · <the time it was due>", and "Due now"
  only within five minutes of the due time. The agent schedules API and MCP
  tool report that missed due time as `next_run_at`.
