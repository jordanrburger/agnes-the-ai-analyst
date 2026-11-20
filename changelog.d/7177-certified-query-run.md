### Added
- **Run a certified query as yourself.** `agnes certified-query run <slug> --param name=value`,
  the MCP tool `certified_query_run` (also in Agnes chat, without an approval card) and
  `POST /api/certified-queries/{id}/run` run a certified query on the server under the caller's
  own table grants, tool grants and own sign-in to each source its inputs read, and return the
  same answer: the rows, whether they were cut off, the certification state, the daily check
  and, per input, its row count, pages and fetch time. Every run fetches its inputs again; a
  caller who has not signed in to a source gets `input_needs_connection` with a link to
  connect, and any failed or incomplete input fails the run with its `input_*` code. The row
  limit is the new setting `certified_queries.run_max_rows` (default 1000). Runs are audited as
  `certified_query.run`. Queries with inputs need the rollout switch `certified_query_mcp_inputs`.
