### Fixed

- `POST /api/query` (and the MCP `query` tool, `agnes query` on the server,
  artifact live data and `POST /api/query/hybrid`) now caps the size of an
  answer, not only its rows: once the rows reach `query.max_result_bytes`
  (default 256 MiB, editable in `/admin/server-config`), Agnes stops taking
  rows and the answer returns the rows that fit with `truncated: true`. Before,
  a query of wide rows had Agnes copy its whole result into the response, up
  to about 1 GB for the default 1,000 rows. The cap bounds those copies and the
  response; the query engine's own result stays bounded by the row limit and
  `query.timeout_s`. `agnes query` names the size limit among the possible
  reasons when a result has fewer rows than `--limit`.
