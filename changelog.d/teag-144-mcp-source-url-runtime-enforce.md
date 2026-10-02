### Changed
- **BREAKING** **An MCP source whose url fails the source url policy is now
  refused at call time by default.** `mcp.source_url_runtime_enforce` defaults
  to on, and the check now runs at every credentialed dial of an http/sse
  source, before the stored credential is resolved: passthrough tool calls
  (REST, SSE, Streamable HTTP), scheduled materialize, admin introspection and
  an analyst's own connection test. Newly refused: a link-local, reserved,
  multicast or unspecified literal IP (for example a cloud metadata address), a
  cleartext `http` url to a public literal IP, a non-http(s) scheme and a
  missing host. Private, loopback and hostname urls (`http://10.0.0.5:8080/mcp`,
  `http://localhost:3000/mcp`, `http://mcp.internal:8080/mcp`) keep working,
  and stdio sources are not affected. Each affected enabled source is logged as
  a WARNING at startup; stored rows are never changed. **Operator step before
  upgrading:** run `agnes admin mcp source list` and fix the url of every row
  whose `url_policy_verdict` is `would_refuse`, or set
  `mcp.source_url_runtime_enforce` to `false` in `/admin/server-config` to keep
  the previous, unenforced behaviour.

### Fixed
- **The "Breaking" tag on What's new is readable in the paper theme.** It now
  sits on the page surface, so its red text meets the WCAG AA contrast ratio.
