### Added
- **Every MCP source shows its last check and who created it.** The MCP
  sources list, the source page and `agnes admin mcp source list` / `show`
  say whether the latest real call got through, how long ago, and the last
  error (phase, class, HTTP status, a short scrubbed message), plus the
  creator: the admin, or the buying agent and the person who funded it.
  `Test connection` returns the fresh result, or says it was blocked before
  dialing. Needs Postgres; the DuckDB backend shows "Unavailable".

### Changed
- **An agent whose MCP call fails is told the connection in Agnes broke.**
  The error reads `Connection to MCP source "<name>" failed: …`, worded for
  could not connect, no answer in time, rejected credential or an error from
  the source, says it is not a problem with the service behind it, and gives
  the last successful call. Admins see the source name too. Raw exception
  text is no longer forwarded.
- **The MCP sources status badge no longer says "Connected".** It describes
  the configuration (Ready, Per user, Needs auth, Needs setup, URL refused,
  Disabled); whether calls actually work is the new Last check column.
