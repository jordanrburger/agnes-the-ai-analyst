### Added
- **A failed workflow run can be run again from the step that failed.** "Run again from the failed step" on a
  failed live run, `agnes workflow rerun`, MCP `workflow_rerun` and `POST /api/workflow-runs/{id}/rerun` start a
  new live run that takes over every step that finished in the failed one, including finished branches and loop
  rounds and a send settled as sent after the run failed when its answer was kept (always for an email),
  without sending or approving it again, and runs the failed step and the rest. The workflow's owner or
  an active deputy may do it once per failed run; a deputy's rerun is recorded and the owner is told. It is
  refused while the failed run still has something in flight and, for now, when the run failed inside a rework
  block or a nested workflow. See [Workflows](/documentation/workflows).
