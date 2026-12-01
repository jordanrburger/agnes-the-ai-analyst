### Fixed
- `agnes agent profile set --run-budget-usd`, `agnes app fetch --timeout`, `agnes chat admin-change wait --timeout`,
  `agnes admin memory use-judge --max-usd` and `agnes admin user daily-budget set` refuse `nan` and infinity while
  reading their arguments, with a usage error naming the parameter. The help of the two bounded options now states
  their range.
