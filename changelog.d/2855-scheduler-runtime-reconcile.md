### Fixed
- **Turning on the support mirror at runtime now retries failed sends without a scheduler
  restart.** The scheduler used to decide its job rows once, at start, so a `support-sync`
  retry row was missing on an instance where the mirror was switched on later, and a changed
  `support.retry_interval` was ignored. The scheduler now re-derives its rows every minute:
  a new row is added, a changed cadence is applied, and a row that is no longer configured
  is dropped after two consecutive checks (so a brief vault or database error does not
  unregister it). The `support` section in `/admin/server-config` is now reported as live.
  Other sections that still report "restart" for a scheduler row (`session_analysis`,
  `extraction`, `acl_sync`) now also apply within a minute; their classification is unchanged
  for now.
