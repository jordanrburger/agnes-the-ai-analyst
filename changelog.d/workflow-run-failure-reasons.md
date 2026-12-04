### Fixed
- **A workflow step that was blocked until its time limit ran out now says what
  blocked it.** A step of an agent that was edited after activation used to end
  as "the step ran past its time budget"; it now ends with the reason, for
  example that the agent was edited and the workflow needs to be activated
  again.
- **A run that ends because you activated another version is no longer counted
  toward pausing the workflow.** Its error now says that another version was
  activated, or the workflow was deactivated, while the run was open.
- **A question to a person shows when it really ends.** It lasts no longer than
  the workflow's own time limit (`budget.minutes`), where it used to show the
  72-hour approval limit even when the run would end sooner.
- **A question whose text comes out longer than 10,000 characters is shortened
  instead of failing the run.** Its last line says how long the full text is.
