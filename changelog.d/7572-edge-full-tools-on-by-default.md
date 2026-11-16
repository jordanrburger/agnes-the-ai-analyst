### Changed
- **A cloud agent behind your company sign-in gets the same tools as any other MCP connection by default.**
  `features.mcp_edge_full_tools` is now on unless an admin turned it off: **Tools the agent may use** alone
  decides, so listing a tool that changes something lets the agent use it, and an empty list gives the agent
  every tool the person may use. A list of tools that only read keeps serving exactly those tools. To keep the
  old read-only profile whatever the list says, turn **Same tools as any MCP connection** off. See
  [Cloud agents through your company sign-in](/documentation/admin-edge-identity).
