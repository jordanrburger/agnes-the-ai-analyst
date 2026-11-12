### Added
- **Facts from draft documents can be marked provisional.** With `graph.document_status` on (off by default), every
  claim keeps its document's status, taken from the status the source reports for the file, else from the
  document's own node, else from the document's opening (a `Status:` line, its first heading or its file name).
  Search and neighbour reads show a value only drafts give as `provisional` and prefer a final value over a draft
  one, each claim carries `document_status` and `provisional`, and exact answers (`graph_aggregate`,
  `agnes graph aggregate`, `POST /api/graph/aggregate`) leave provisional values out, count them as `provisional`,
  and include them with `include_provisional` / `--include-provisional`. Which statuses count is
  `graph.provisional_document_statuses` (draft, proposed, superseded by default), and which node attributes hold a
  status is `graph.document_status_attributes`. `graph.document_status_routes` turns a route off, and each Graph
  Ingest response and extraction pass report counts the documents each route marked (`document_status_routes`).
  Graph Ingest accepts an optional `status` on each document row.
