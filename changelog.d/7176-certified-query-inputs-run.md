### Added
- **Certified queries with MCP inputs can be certified and are checked daily.** Certifying
  a query that declares inputs calls each tool as the query owner, with the owner's own
  sign-in, loads its rows as a table only that run can read, runs the SQL with them and
  compares the result with the reference; the daily check repeats this as the owner the
  query was certified for, also when no artifact uses the query. A number is never computed
  from part of an input: a failed, refused, throttled, capped, timed-out or incomplete call
  stops the run with an `input_*` code that names the input (`input_needs_connection`
  carries a link to connect the source). The calls use the `artifacts.limits.max_fetch_*`
  limits, a daily call budget per query and `artifacts.limits.query_timeout_s`, and are
  audited as `mcp.passthrough_call` with `via` and `run_kind`. An artifact cannot use a
  certified query with inputs yet (`422 certified_query_inputs_not_supported`). Behind the rollout switch
  `certified_query_mcp_inputs`.
