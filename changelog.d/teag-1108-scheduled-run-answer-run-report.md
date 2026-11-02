### Fixed
- The answer of a scheduled agent run no longer ends with the raw
  `run_report` block in `agnes agent job` and `GET /api/v1/jobs/{id}`; the
  run's report is still recorded on the run.
