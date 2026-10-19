### Added
- **Agent schedules run in a time zone.** A schedule can name an IANA zone, so
  "every working day at 09:00 Europe/Prague" fires at 09:00 local time before
  and after a daylight-saving change. A time that does not exist on the
  changeover day fires at the first valid minute after the gap, and an
  ambiguous one fires once, at its first occurrence. Schedules without a zone
  keep running in UTC. Set it with `timezone` on the schedule API, with
  `agnes agent schedule add|edit --timezone <zone>` (`--clear-timezone` goes
  back to UTC), or in the agent builder, which now uses your browser's time
  zone for a new schedule. Needs the Postgres app-state backend.

### Changed
- **Agent schedules refuse cadences that cannot work for an agent.**
  `on_change`, `manual` and `every 0m`/`every 0h` now answer `400
  invalid_schedule` instead of being accepted and never running (or running on
  every sweep).

### Fixed
- **Agent schedule changes are audited under their catalogued names.** Create,
  update and delete were written as `agent_schedule.*`, which the audit
  catalog does not list; they now use `agent_schedules.create|update|delete`
  and record the time zone.
