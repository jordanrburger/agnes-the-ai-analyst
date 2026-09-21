### Added

- Session analysis: the sweep cadence can be written as a duration —
  `session_analysis.interval: 1 week` (also `1 day`, `12h`, `90m`,
  `every 6 hours`, or a bare number meaning minutes). `/admin/server-config`
  offers it as a field and refuses a value the resolver could not read,
  rather than accepting it and silently falling back an hour later.

### Changed

- Session analysis: the cadence ceiling moved from 1 day to 1 week, so
  "sweep less often than daily" is expressible at all. `interval_minutes`
  keeps working unchanged for existing configs; `interval` wins when both
  are set.
- `/admin/session-analysis` states the cadence in words ("Runs every 1 week")
  instead of raw minutes.

### Fixed

- `docs/session-analysis.md` documented neither cadence key and claimed
  `SCHEDULER_SESSION_FACETS_INTERVAL` was the only thing that set the
  cadence; it has been an override, not the source, since the config knob
  landed.
