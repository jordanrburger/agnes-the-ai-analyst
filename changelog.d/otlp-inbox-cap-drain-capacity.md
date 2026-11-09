### Fixed
- **Session telemetry keeps up with a busier instance.** The worker now processes
  stored telemetry batches on 8 slots instead of 4. A full inbox has its own
  outcome, *Refused, inbox full*, on the telemetry health report instead of being
  counted as a database that did not answer, and the report's verdict names it.
  Near the inbox limit the receiver reads the pending total at most four times a
  second per process rather than on every request, so a full inbox adds far less
  database load.
