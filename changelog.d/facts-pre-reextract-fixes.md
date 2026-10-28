### Fixed
- **A slow graph edges or evidence read now answers with a hint instead of
  the database error.** `POST /api/graph/edges`, `GET /api/graph/{id}/claims`
  and the `graph_edges` and `graph_claims` MCP tools answer a statement
  timeout with `504 {"reason": "facts_edges_timeout" | "facts_claims_timeout",
  "hint": ...}` naming how to narrow the request, as search and neighbors
  already did, instead of passing on the raw SQL error.
- **SharePoint fact extraction keeps only the ontology's types.** Nodes and
  edges whose type the ontology does not define, and edges pointing at an
  id with an unknown type prefix, are dropped before ingest and counted as
  `facts_dropped_off_ontology` in the pass report, so junk types such as
  `for_client` no longer appear as nodes.
