### Added
- **The agent builder can attach MCP connections.** The Capabilities step
  now lists the MCP servers your groups may use, with their tool names and a
  "Can change data" / "Read-only" marker, and adding one gives the agent
  those tools. Search finds a connection by its name or a tool name, and an
  empty list tells you where an admin registers one. `POST`/`PUT
  /api/v1/agents` accept `connections` (MCP source ids) and return it; leaving
  it out keeps the connections set through the CLI or the scope API, while
  sending a list (including an empty one) makes the builder the owner of
  that list for the save.
