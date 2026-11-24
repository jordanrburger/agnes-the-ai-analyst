### Changed
- **The graph steers an agent with the instance's own entity types.** The Library filter
  menu (`GET /api/graph/facets`, `agnes graph facets`, the `graph_facets` tool) now
  defaults to the first four types of the instance's ontology that are not person types,
  instead of the fixed client, industry, service offering and document type. Set
  `graph.facet_types` in `instance.yaml` to pin the list; an instance that relied on the old
  four and keeps those types in its ontology sets it to `["client", "industry",
  "service_offering", "doc_type"]`. The knowledge-graph guidance in the workspace prompt and
  in agent profiles no longer names clients, industries or example customers, and lists the
  instance's own entity types.
