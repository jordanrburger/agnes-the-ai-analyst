### Fixed
- **Graph tool results now reach agents marked as untrusted.** `graph_search`,
  `graph_neighbors`, `graph_edges`, `graph_claims`, `graph_facets` and
  `graph_type_map` carry `untrusted: true` and a `notice`, and quotes, aliases,
  attribute values, attribute names that are not plain identifiers, facet labels
  and document names and paths arrive between
  `UNTRUSTED_ARTIFACT_CONTENT` markers, so instructions in a document cannot
  pass as Agnes's own words. `agnes graph` prints the same markers, and adds the
  flag and notice to `--json`. The fence counts toward the tool output budget,
  so a large result keeps fewer edges or subjects than before, and
  `graph_search` and `graph_facets` now disclose a cut with `truncated_note`.
