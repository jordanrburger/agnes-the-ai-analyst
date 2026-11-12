### Fixed
- **The artifact security check no longer queues behind background work, so
  live data on a viewer-mode artifact appears within seconds of a publish.**
  The check is queued ahead of the light lane's background jobs, and an
  admin re-run of a version whose check is still queued keeps that queued
  check instead of starting over at the back of the queue.
