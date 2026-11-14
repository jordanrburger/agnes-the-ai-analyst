### Changed
- **The knowledge graph is on by default on Postgres-backed instances.**
  The `graph` switch (`graph.enabled`, *Knowledge graph* in
  `/admin/server-config`) now starts on, so the graph search, neighbours and
  claims tools and routes answer instead of reporting the graph as switched
  off. Turning it on extracts nothing and costs nothing: with no claims the
  tools return empty results, and claims only arrive from the extraction stage
  (`extraction.facts.enabled`, still off by default because it spends model
  tokens) or from an external producer. An instance that saved the setting off
  keeps it off; DuckDB-backed instances still answer the typed 501.
