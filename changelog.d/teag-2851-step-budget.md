### Fixed
- **An agent stops at its budget instead of overshooting it with one long
  answer.** The broker cuts each model call's answer to what is left of the run
  budget (for a workflow agent step, the step's budget), counting what the
  request already costs, and refuses the call once not even a short answer
  fits. A step with a 0.50 USD budget had spent 2.58 USD in one 128,000-token
  answer.

### Added
- **A workflow agent step that stops at its budget says so.** It fails with
  `step_budget_reached` ("It reached its budget.") instead of a
  schema-validation error. The run shows what it spent of what it had, the
  agent's last answer under Details, **Raise the step budget** and **Run again
  from the failed step**. The agent editor's Execution section says how many runs stopped
  at a budget in the last 7 days, with **Raise budget**. One dialog raises the
  step's budget in a new version or the agent's run budget, lists every limit
  that applies, marks the one that stopped the run and shows what one answer of
  the model can cost. See [Workflows](/documentation/workflows).

### Changed
- **A raised or lowered agent run budget reaches active workflows at once.**
  A workflow agent step is now bound by the agent's current run budget instead
  of the one pinned when the workflow was activated, so raising it needs no new
  activation. The step's own budget, the workflow's budget per run and the
  admin ceiling still bound it, a step already running keeps the budget it
  started with, and a borrowed copy of an agent keeps the budget it was lent
  with.
