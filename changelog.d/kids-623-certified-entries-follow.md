### Added
- **Certified queries with MCP inputs work in artifacts.** With `certified_query_mcp_inputs` on, a report in
  viewer mode can use a certified query whose SQL joins MCP inputs with Agnes tables. Each reader's rows are
  fetched with that reader's own sign-in; a reader without it sees the sign-in link instead of numbers. Shared
  data is refused with `409 input_needs_viewer_mode`.

### Changed
- **Reports follow the newest certification of a certified query.** After a query is changed and certified again,
  every report that uses it, existing, shared and public ones included, shows the new version at its next refresh
  without a republish. Rows computed for an earlier certification are withheld until then. When the parameters
  stored in the report no longer fit, nothing runs and the error names the parameter. With `metric_governance` off,
  reports follow no newer certification.
