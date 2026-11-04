### Fixed
- Graph API routes and MCP graph tools now report `graph_disabled` with a hint
  naming `graph.enabled` when the knowledge graph is switched off, instead of
  the obsolete `facts_disabled` error. The HTTP status remains 404.
