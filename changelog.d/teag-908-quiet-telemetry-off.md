### Fixed
- **The Telemetry admin page no longer sends a failing request when quiet telemetry is off.**
  `/admin/telemetry` asked `/api/admin/telemetry/quiet` on every load, which
  answered 404 and logged a console error while `features.quiet_telemetry` was
  off; it now asks only when the switch is on.
