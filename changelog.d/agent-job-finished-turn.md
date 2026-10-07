### Fixed
- **A background agent job whose turn already finished now returns its answer
  at once instead of holding a worker slot for 30 minutes.** The job collecting
  an agent's answer treated the session's `ready` greeting as "something is
  still happening" and waited out the full job timeout for a `done` frame that
  had already gone out; queued agent jobs backed up behind one another and
  delayed scheduled maintenance. A wait that does run out now also keeps the
  turn's error in the job result.
- **A lost worker no longer re-sends an agent's prompt.** A background, scheduled,
  triggered or artifact-watch agent run whose worker died mid-turn was picked
  up again and its prompt sent a second time (with a possible second paid
  purchase). Such a job now fails with `lease expired after max attempts`;
  a job that only waits for an already-running turn is still resumed.
