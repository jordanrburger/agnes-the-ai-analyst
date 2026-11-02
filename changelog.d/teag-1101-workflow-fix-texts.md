### Fixed
- **Workflow fix hints now lead somewhere that works.** A `call` step naming an
  unknown action points at `agnes workflow dsl` (MCP `workflow_dsl`), which lists
  the action contracts, instead of the nonexistent `agnes workflow contracts`. The
  `budget_redo_unfundable` readiness check now suggests the largest budget for the
  rewritten step that the workflow budget can pay for, instead of a fixed
  `budget: {usd: 0.5}` that could make the shortfall worse.
