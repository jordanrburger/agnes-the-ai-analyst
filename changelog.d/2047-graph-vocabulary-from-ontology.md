### Changed
- **The graph steers an agent with the instance's own entity types.** The Library filter
  menu (`GET /api/graph/facets`, `agnes graph facets`, the `graph_facets` tool) now
  defaults to the first four types of the instance's ontology that are not person types,
  instead of the fixed client, industry, service offering and document type. Set
  `graph.facet_types` in `instance.yaml` to pin the list; an instance that relied on the old
  four and keeps those types in its ontology sets it to `["client", "industry",
  "service_offering", "doc_type"]`. A default facet list leaves out a type with nothing the
  caller can see. The knowledge-graph guidance in the workspace prompt, in agent profiles and
  in the MCP tool descriptions no longer names clients, industries or example customers.
