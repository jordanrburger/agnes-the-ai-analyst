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
