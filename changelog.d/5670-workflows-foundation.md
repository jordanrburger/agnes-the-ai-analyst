### Added
- **Workflows: write, check, save and read a process as a declarative workflow.** A
  workflow is a goal, a trigger, bindings and steps (agent, call, human, nested
  workflow) joined by do, switch, fork and for, stored as a kind of Artifact.
  `agnes workflow dsl|validate|list|show|create|update`, the `workflow_*` MCP tools
  and `/api/workflows*` check a definition before it is saved and return every
  problem with a code and a path: unknown actions, a destination taken from an
  agent's answer, a write without a declared approval, an unbounded loop, a
  step profile that widens its agent, nesting too deep or in a loop. Actions come
  only from reviewed action contracts (Linear read and comment, Slack post message,
  Artifact update). Saving a version never activates or runs it; activation, runs
  and approvals arrive later. Off by default behind the `agent_workflows` switch
  (Postgres and Artifacts required); see `docs/workflows.md`.

### Changed
- **Trashing a workflow pauses it, an ownership transfer pauses it and ends the old
  owner's authority, and a version an activation pins cannot be deleted or purged.**
  These only apply to workflows; other Artifacts are unchanged.

### Internal
- New Postgres tables for workflow definitions, activations, runs, invocations,
  approvals, receipts, budget reservations and cross-run event keys (Alembic
  `0403_agent_workflows`), with PG-only repositories and
  `ArtifactsService` accepting a callback that writes a typed row in the version's
  own transaction. ADR 0016.
