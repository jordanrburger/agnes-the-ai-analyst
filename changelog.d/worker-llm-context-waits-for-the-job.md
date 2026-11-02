### Fixed
- A worker lane that was cancelled while it stopped a finished job's
  heartbeat no longer swallows the cancellation and keeps claiming jobs.
  Shutdown used to wait out the full 45-second drain budget for it and then
  carry on while the lane could still reach the database.

### Internal
- The worker LLM-context tests wait for the handler to run instead of giving
  the worker a fixed 0.6-second window, which a slow CI runner could miss.
