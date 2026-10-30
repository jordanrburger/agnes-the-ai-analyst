### Fixed
- **Re-projecting every telemetry session no longer delays live sessions.**
  `python scripts/backfill_usage_turn_days.py --reproject-telemetry` queued one
  projection job per session at the same priority as live projections, so on a
  large instance every live session, and every other job on the worker's light
  lane, waited behind the whole backlog for hours. It now queues one
  background job that re-projects the sessions in steps of about 30 seconds,
  holds at most one light-lane slot and runs only when nothing else on that
  lane is waiting. `--reprojection-status` shows how many sessions are done and
  how many remain, `--stop-reprojection` stops it, and running
  `--reproject-telemetry` again resumes a stopped one and queues nothing while
  one is in progress. The telemetry health page names a running re-projection
  as the reason reports are behind.
