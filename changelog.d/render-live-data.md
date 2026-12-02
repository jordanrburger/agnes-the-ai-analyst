### Fixed
- **A render no longer reports "no errors" while a live-data card shows
  Unavailable.** An artifact render (`artifact_render`, `agnes render`) now opens
  the page with a read-only data credential bound to the render job and the
  caller's own access, waits for the numbers the page shows within the render's
  time limit, and reports `live_data` per query (loaded, refused, failed, still
  running or not asked for). Data that did not load makes the render
  `errors_found`. An agent's render reads shared data it may see and reports
  each reader's own (viewer) data as refused. New setting
  `render.capture_reserve_seconds` keeps time for the remaining viewports.
- **A render's live data follows the credential that asked for it.** Signing out
  or revoking the PAT ends the render's data on the next call; a render keeps
  the asking conversation's audience, reads only the query set of the version it
  shows (`version_not_current` otherwise), may run filtered reads, waits within
  the job's own deadline, and reports `unstable` when the data kept changing.
  Chat sessions, agent sessions and MCP connector tokens are followed through
  the same check normal sign-in uses; `live_data` is the page's own account of
  itself and never proves the numbers are right.
