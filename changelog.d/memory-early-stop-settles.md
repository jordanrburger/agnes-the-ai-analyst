### Changed
- **A memory check that stopped early can still settle without a reviewer.** With `memory_check_early_stop` and
  `memory_settle_unproven` both on (under `approval_policy: auto`), a new item whose runs without it finished at
  1.0 is closed as already known even when the runs with it were cut short, and a stopped check whose runs with it
  already failed against that baseline reads `regression`. Anything the finished attempts do not prove still waits
  for a person, and nothing extra is run. The proposal page shows **Stopped early** with which arms finished, the
  review API returns `verification.stopped_early`, and the already-known audit row carries `stopped_early`. See
  `docs/corporate-memory-v2.md`.
