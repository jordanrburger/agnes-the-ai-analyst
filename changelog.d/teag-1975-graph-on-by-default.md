### Changed
- **The knowledge graph is on by default on Postgres-backed instances.**
  The `graph` switch (`graph.enabled`) now starts on, so the graph routes and
  tools answer instead of reporting the graph as switched off. Nothing is
  extracted and nothing is spent until extraction (`extraction.facts.enabled`,
  still off) or an external producer adds claims. An instance that saved the
  setting off keeps it off; DuckDB-backed instances still answer the typed 501.
