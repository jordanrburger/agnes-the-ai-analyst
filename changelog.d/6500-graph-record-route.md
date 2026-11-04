### Added
- **The Record Route fills the graph from tables, metrics and artifacts with no LLM call (`graph.record_route`, `graph_record_route`, off by default).**
  An hourly sweep records that an artifact uses a table or a metric and that a metric is computed from a table,
  so people can ask what depends on either. It needs `graph.source_anchors` on too. Only names enter the graph, and
  never a table's rows, or anything else on a table anchor; the writer refuses it. `agnes admin graph records reconcile`
  (`POST /api/admin/graph/records/reconcile`) runs it by hand and refuses chat and MCP connector tokens.
- **A graph Claim that cites a Source Record now links to that object's own page,** as `source_record` on REST and MCP,
  in `agnes graph claims`, and in the Library's evidence panel, which used to report that the document could not be loaded.
- **Metrics can be Source Records.** A metric's Claims need access to every table it names, as on the metric API.
  `scripts/leak_matrix.py` takes `{kind: metric}` as a `fact_subjects[].source`.

### Changed
- **Listing a graph type with no search term stays fast on large types once Source Record claims are live.**
- **Stable ids no longer show as a graph name.** `artifact:id:…` keys are hidden from labels and alias lists. Two
  Source Records with one title stay two entities, the second named `title [id]`.
- **`graph.source_anchors` now also covers metrics.** An anchor's link is set by the writer, not its caller.
