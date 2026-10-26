### Added
- **Start a workflow from a BPMN 2.0 diagram.** With the `agent_workflows` switch on, `agnes workflow import-bpmn FILE`
  (also `POST /api/workflows/import/bpmn` and the `workflow_import_bpmn` MCP tool) turns a BPMN file into a workflow
  draft and a report of what each element became: tasks into steps, exclusive gateways into a choice, parallel
  gateways into branches, sub-processes into groups. Timers, messages, boundary events and unbounded loops are
  reported as not carried, with the reason. Nothing is saved; the draft is saved with the usual create. See
  [`docs/workflows.md`](docs/workflows.md#importing-a-bpmn-file).
