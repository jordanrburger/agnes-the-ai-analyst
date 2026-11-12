### Fixed
- **A long filtered period in an artifact keeps waiting instead of showing as
  unavailable.** A period or filter whose run took longer than two minutes
  showed "Filtered numbers are unavailable" while the run went on. The page now
  follows the run for as long as the server allows it, says it is still running,
  and shows the numbers when they are ready.
- **A filtered run queued behind a report refresh no longer ends as
  `run_not_found`.** The run's in-flight entry now lasts through the queue wait
  and is renewed when the worker starts the run.
