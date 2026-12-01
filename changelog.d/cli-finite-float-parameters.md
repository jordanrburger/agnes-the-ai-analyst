### Fixed
- Decimal-number inputs of the CLI refuse `nan` and infinity with a usage error naming the option: the options
  `agnes agent profile set --run-budget-usd`, `agnes app fetch --timeout`, `agnes chat admin-change wait --timeout` and
  `agnes admin memory use-judge --max-usd`; `float:` values of `agnes artifact query --filter` and `--param`;
  float-typed `--param` values of `agnes certified-query run`; and number or JSON `--param` values and the `--params`
  object of `agnes app jobs run`. Before, some of these values were sent on or ended in an internal CLI error.
  `agnes admin user daily-budget set` already refused them and now does so while reading its arguments.
