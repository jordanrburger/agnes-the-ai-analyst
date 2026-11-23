### Changed
- **A workflow run shows what it really cost.** An agent step is now charged what
  its agent actually spent once it has finished, not at least its budget bound,
  so a short draft bounded at 0.50 USD costs its few cents on the run, in the
  runs list, in the run detail and in the runs summary. While a step is still
  running or its cost is not known yet the figure reads "so far". The bound
  still has to fit in the workflow budget before a step starts, and the
  readiness check `budget_redo_unfundable` now only flags a rewrite that can
  never start: a workflow budget that is not larger than the rewritten step's
  bound. See [Workflows](/documentation/workflows).
- **BREAKING** for readers of the workflow runs API: a run's `budget`
  (`accounted_usd`, `settled_usd`, `reserved_usd`, `includes_reserved`) is
  replaced by `cost` (`usd`, `final`), and the runs summary's
  `includes_reserved` by `cost_final`; `total_usd` and `average_usd` now hold
  settled costs only. `agnes workflow runs-summary` and the
  `workflow_runs_summary` tool follow.
