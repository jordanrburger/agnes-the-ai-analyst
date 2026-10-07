### Fixed
- **The configuration docs no longer say a session-analysis change needs a
  scheduler restart.** `config/instance.yaml.example` and
  `docs/CONFIGURATION.md` still said the scheduler reads `session_analysis`
  once at start-up and that `SCHEDULER_SESSION_FACETS_INTERVAL` drives the
  cadence. The scheduler re-reads the block on its periodic reconcile, and
  the cadence is `session_analysis.interval`, a duration such as `1 day` or
  `1 week`. The environment override still needs a restart.
