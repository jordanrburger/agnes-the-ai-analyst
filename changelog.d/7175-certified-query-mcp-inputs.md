### Added
- **A certified query can declare inputs from MCP tools.** Next to its SQL, a certified
  query lists read-only tool calls of sources where each person signs in with their own
  account, written like an Artifact fetch; the SQL reads each input by its name and can
  join it with registered tables, and an argument `"$name"` takes a declared parameter.
  Inputs are checked as the person who creates or edits the query, are part of the
  definition hash (existing queries keep theirs) and are shown by
  `agnes certified-query show`, `GET /api/certified-queries/{id}` and the MCP tool
  `certified_query_get`; set them with `agnes certified-query create|update --inputs-file`.
  They are not run yet, so a query with inputs cannot be certified. Behind the rollout
  switch `certified_query_mcp_inputs`, off by default.
