### Fixed
- **A workflow run that the engine could not process no longer stays running forever.** A pass over a run
  that raised an unexpected error used to fail only its job, so the run stayed open, was tried again every
  minute and held back every later scheduled run of the workflow without a notice. The run now ends as failed
  with "the engine could not process this run", the watcher counts it and the schedule goes on to its next
  slot. A `budget.minutes` too large to be a date, which caused this, now sets no deadline.
- **References in a workflow step expand to at most 8 MB of text.** A step whose text repeated a reference to
  a large value many times could build gigabytes in the server's memory before any size limit applied; such a
  step now fails before anything is planned.
