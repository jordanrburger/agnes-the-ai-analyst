### Added
- **The workflow designer shows what it is about to save.** The approval card for a workflow change now reads "Save a new draft of <workflow>, based on version N", says it does not activate or run anything, and lists in words what changes (steps, order, approvals, values a step sends, trigger, budget, who a step runs as, who could newly see what), with the agent's own explanation shown separately. A stale base says the save will be refused. Behind `agent_workflows`.
- **The designer checks readiness after every save.** It calls `workflow_readiness` for the saved version, says what blocks activation, who fixes it and where, and points to "Review and activate version N". An editor who is not the owner is told who the owner is. The check is local and says so.
- **The designer chat opens as "Workflow designer"** with three starters (explain, is it ready, add a step after ...) instead of the general Agnes landing; the last one fills the message box.

### Changed
- **`workflow_readiness` over MCP takes the version and checks locally.** It no longer probes connections or takes acknowledgements; use `agnes workflow readiness` or the workflow page for a live check.
- **`workflow_dsl` explains references in text.** A string input can mix words and references (`Customer count: $count.output.rows.0.n`); a missing result becomes empty text.
