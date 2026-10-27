### Fixed
- **A workflow agent step no longer shows green when one of its tool calls was
  refused or failed.** The attempt now fails with a plain reason naming the tool,
  and the step's `retry` setting applies, even when the agent still returned a
  valid answer. Behind the `agent_workflows` switch.
