### Fixed
- **Edit Keboola Table → Test connection now tests the project you picked.**
  It used to probe only the instance-level token and report `not_configured`
  for a table bound to a per-project connection whose token lives in the
  connection's vault slot, while Discover in the same modal worked. A selected
  project is now probed through its own connection; only the
  "Instance-level (legacy)" choice uses the instance probe.
