### Fixed
- **The MCP tool `store_compose_plugin` now says why a plugin was refused.**
  An unknown component, an invalid name, an empty component list or a failed
  guardrail check reaches the agent with the server's reason (for example
  `component_not_found` or `invalid_name_format`), the same way as every other
  MCP tool, instead of a bare HTTP status with an internal URL.
