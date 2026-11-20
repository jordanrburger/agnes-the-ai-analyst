### Removed
- **The switch Same tools as any MCP connection is gone; the tool list alone decides what a cloud agent gets.**
  An agent behind your company sign-in, such as Grok Bot, always gets the same tools as any other MCP connection
  of that person, narrowed only by **Tools the agent may use**: a filled list allows exactly the tools on it, an
  empty one every tool the person may use. Nothing changes where the switch was on, which has been the default
  since 16 November. Where an admin had turned it off, the agent now gets every tool on the list, including tools
  that change things, and every tool the person may use when the list is empty, so check the list before you
  upgrade. To keep an agent read-only, list only tools that read. See
  [Cloud agents through your company sign-in](/documentation/admin-edge-identity).
