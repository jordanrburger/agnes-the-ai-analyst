### Fixed
- **Autoscaling now grows an app whose process was killed for memory inside a running container.** The
  supervisor's "terminated by SIGKILL" log line counts as memory pressure.
- **A resize made while the apps runner is unreachable is checked on a later pass.** The decision is recorded as
  `resize_unverified_runner_unreachable`, the admin notification says the check could not be made, and the next
  pass puts the old size back when the app does not answer.
