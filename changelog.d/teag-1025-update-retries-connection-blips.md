### Fixed
- **A single dropped connection no longer fails a step of the session-start `agnes update`.** CLI reads (GET)
  that fail on a brief connection error ("Can't reach the agnes server", a connection reset) are retried up to
  three times after 0.3, 1 and 3 seconds, so the initial-workspace check, the data pull's manifest and the other
  update reads ride out a network blip. Only reads are retried, only while the failures come within the first five
  seconds, and never a timeout, an upload or a change; the MCP server and callers with their own deadline still
  fail at once. A server that stays unreachable fails with the same message as before, about 4 seconds later.
- **The `agnes update` report names why a step failed.** The marketplace step recorded only `check exit=1` (or the
  bootstrap or reconcile exit code), and any other step that stopped with an exit code recorded only
  `exit_code=1`; the error the step printed now follows, in the report and in `.claude/agnes/update.log`.
