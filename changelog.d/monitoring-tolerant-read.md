### Fixed
- **Home's monitored numbers keep loading after a rollback to an older build.** A stored
  monitoring result written by a newer build can carry assessment fields this build doesn't
  know. Reading those results now ignores the unknown fields instead of failing the
  monitoring brief and evaluation endpoints with a 500 until every check re-runs. The
  model's own assessment output is still validated strictly.
