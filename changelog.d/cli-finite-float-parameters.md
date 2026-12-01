### Fixed
- `agnes agent profile set --run-budget-usd`, `agnes app fetch --timeout`, `agnes chat admin-change wait --timeout`,
  `agnes admin memory use-judge --max-usd`, `agnes admin user daily-budget set` and the `float:` values of
  `agnes artifact query --filter` and `--param` refuse `nan` and `inf` with a usage error, instead of sending them on
  or failing with an internal CLI error.
