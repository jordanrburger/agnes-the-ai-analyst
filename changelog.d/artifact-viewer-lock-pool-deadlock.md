### Fixed
- **Agnes no longer stops responding when many readers refresh the same viewer-mode artifact at once.**
  A refresh held the artifact's cache lock while it checked the reader's table access, which needed a
  second database connection; with enough concurrent refreshes queued on the lock, every connection was
  taken and sign-in, health checks and jobs timed out until the app was restarted. The access checks now
  run after the lock is released.
