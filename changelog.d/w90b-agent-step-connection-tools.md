### Added
- **A workflow's agent step can read with a tool of a connection.** List
  `$bindings.<connection>.<tool>` under the step's `tools:` and its agent may
  call that tool itself, with arguments it chooses, for example to look up the
  accounts it is asked to review. Only tools an administrator marked read-only
  are allowed, the agent still uses only tools it has itself been given, an
  agent step never writes, and the tool is pinned when the workflow is
  activated, so a change to it stops the step until the owner activates again.
  See [Workflows](/documentation/workflows).
