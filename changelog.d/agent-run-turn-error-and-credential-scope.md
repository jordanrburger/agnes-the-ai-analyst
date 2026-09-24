### Fixed
- **A background agent run whose turn ended on an error is now `failed`, not
  `succeeded`.** A scheduled or triggered run whose engine refused the turn
  (or whose runner crashed, or hit a budget cap) finished its job normally
  with no answer, and the run history showed an empty success; it now shows
  `failed` with the error's kind and message.
- **The `/agents` builder's Credentials section offers only MCP sources in
  the agent's connection scope.** A source outside it could only be refused
  on save; the picker now says how many were left out and why, and the
  refusal no longer points at the Capabilities section, which cannot change
  an agent's connections.
