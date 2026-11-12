### Added
- **Workflows can run without being visible.** A new switch,
  `features.agent_workflows_engine` (off by default), runs the workflow engine,
  schedules, actions and signed triggers while `features.agent_workflows` stays
  off. People get 404 on every workflow page, route and MCP tool; admins see only
  Instance Workflows (owned by the Agnes system identity) and cannot create one.
  `features.agent_workflows` keeps its meaning, so nothing changes on instances
  that already use workflows. See /documentation/workflows.
