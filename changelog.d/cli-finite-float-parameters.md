### Fixed
- Decimal-number inputs of the CLI refuse `nan` and infinity with a usage error naming the option: the options of
  `agnes agent profile set --run-budget-usd`, `agnes app fetch --timeout`, `agnes chat admin-change wait --timeout` and
  `agnes admin memory use-judge --max-usd`, and `float:` or number-typed `--param` and `--filter` values of
  `agnes artifact query`, `agnes certified-query run` and `agnes app jobs run`, including numbers inside their JSON
  values. Before, some of these values were sent on or ended in an internal CLI error. `agnes admin user daily-budget
  set` already refused them and now does so while reading its arguments.
