### Added
- **Certified-query inputs are safe for money and steadier in daily use.** A fetch column
  can be typed `DECIMAL(p,s)`: an amount sent as text (`"990691.91"`) is kept exactly,
  and so is a JSON number of up to 15 significant digits; a value that does not fit is a
  type error and nothing is rounded by Agnes (a longer JSON number is refused when the
  loss is visible, but can be rounded before Agnes reads it, so send it as text), so a sum
  certifies against a decimal string with zero tolerance; Artifact fetches accept the type
  too. When a tool call of certifying, the daily check or a direct run is throttled and names a wait (Agnes's own
  rate limit, or an upstream HTTP 429 with `Retry-After`), Agnes waits and calls again
  (after at least one second) while the wait ends before the run deadline, instead of
  failing with `input_throttled`. A declared column that is in no row of an answer stops
  certifying and the daily check with `input_column_missing`, naming the input and the
  column; a run loads it as empty values and names it (`inputs_meta[].missing_columns`,
  `agnes certified-query run`, `certified_query_run`). A certification stores a row count and hash of every input, each daily check
  compares its rows with them, and `agnes certified-query show`, the API and
  `certified_query_get` list the inputs that changed since certification
  (`check.inputs_changed`). Behind the rollout switch `certified_query_mcp_inputs`.

### Changed
- **An upstream HTTP 429 on an MCP passthrough call is reported as throttled.** The call
  service returns `throttled` / `upstream_rate_limited` with the upstream's `Retry-After`
  instead of a generic upstream error; `POST /api/mcp/passthrough/tools/{tool_id}/call` still answers
  502, and an Artifact, with fetches or certified queries, still fails without a retry.
- **A certified query with an input column that was never in the data fails its next daily check.**
  Artifacts that show it are then no longer marked verified, until the source sends the
  column again and a check passes, or the column path is corrected and the query certified again.
