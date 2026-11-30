### Added
- **A person step in a workflow can ask whoever started the run.** Pick **Whoever started the run** as the
  step's **Person** (`human: $run.starter`): the person who pressed Run or filled in the workflow's form gets
  the question, and their answer continues the run. A run nobody started (a schedule, a webhook or a Jira event)
  asks the owner, or the person or role chosen under **If nobody started the run** (`fallback`), and the
  readiness check says who that is. An approval never goes to the person who started the run. See
  [Workflows](/documentation/workflows).
