### Added
- **An instance workflow can run its granted service app job and wait for the result.** The `app.run_job`
  step starts the one job an admin granted the workflow and finishes when the job run ends, with the job's
  status, exit code and summary as its output. Each run starts the job at most once, also across a server
  restart: the step key and the job run are recorded together, and after a crash the run finds and keeps
  watching the job it started. The job's timeout is cut to the time left in the run, so it stops at the run's
  time limit, and `budget.minutes` is required. See
  [Admin guide: instance workflows](/documentation/admin-instance-workflows).

### Fixed
- **A job whose start the apps runner did not confirm no longer frees the slot for a second run.** It stays
  running until the next check finds its container or marks it lost, instead of being marked failed at once
  while the container might be up.
