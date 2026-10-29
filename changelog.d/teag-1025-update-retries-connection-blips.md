### Fixed
- **A single dropped connection no longer fails a step of the session-start `agnes update`.** Inside `agnes update`,
  a read (GET) that fails on a brief connection error ("Can't reach the agnes server", a connection reset) is tried
  again after 0.3, 1 and 3 seconds, so the initial-workspace check, the data pull's manifest and the other update
  reads ride out a network blip. Only reads are retried, no retry starts more than five seconds after the first
  try, and a timeout, an upload or a change is never retried. Other commands still fail at once. A server that
  stays unreachable fails the step with the same message as before, about 4 seconds later, and the rest of that
  run's reads fail at once instead of retrying again.
- **The `agnes update` report names why a step failed.** The marketplace step recorded only `check exit=1` (or the
  bootstrap or reconcile exit code), and any other step that stopped with an exit code recorded only
  `exit_code=1`; the error the step printed now follows, in the report and in `.claude/agnes/update.log`.
- **Waiting for an upgrading server survives a dropped connection.** While a read waits for the server to come
  back from an upgrade, a connection reset during the wait no longer ends it early.
