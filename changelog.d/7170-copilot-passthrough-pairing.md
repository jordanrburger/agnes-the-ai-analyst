### Fixed
- **Copilot chat no longer denies every call to a passthrough MCP tool.** A tool that an MCP source serves
  through the `agnes` server is named `<source>.<tool>`; the Copilot runtime read a dotted name as
  `unauthorized_tool`, never registered the call, and the pre-tool check denied it with "The tool call cannot be
  uniquely paired with its registered execution". The call is now paired and reaches the approval gate, the
  transcript and the plugin hooks (before and after the call) as `mcp__agnes__<source>.<tool>`, and a subagent
  whose `tools` list names such a tool is offered it. Two waiting calls that share a model-facing name and
  arguments but belong to different tools are denied instead of paired.
