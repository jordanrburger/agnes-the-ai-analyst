### Fixed
- **Session telemetry keeps up when a long session sends more batches.** Every stored batch used to
  count all events of its session again, so a session with 165,000 events made each of its batches
  read the whole month of events and the inbox fell behind at peak. The event count is now carried
  forward by what each batch adds and removes; the first and last event times still come from the
  index, and every count stays exactly what a full recount gives.
