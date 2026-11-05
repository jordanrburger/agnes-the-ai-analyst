### Added
- **Exact answers from the knowledge graph, behind a switch that's off by
  default.** With `graph.exact_answers` on, `POST /api/graph/aggregate`, `agnes
  graph aggregate` and the `graph_aggregate` tool give an exact count, sum,
  average, median, minimum or maximum over one node type or one relationship
  type, with range filters and group-by. The number covers only what the caller
  can read, and it says so. It takes one value per fact per period, and facts it
  can't use are left out and counted: `conflicted`, `unparsed` or `no_value`.
  Rows and groups come in pages, and the output limit can't cut the number. Past
  `graph.aggregate_max_concurrent` a caller gets a busy answer with no queue. It's
  refused while the SharePoint read model is `document`.
