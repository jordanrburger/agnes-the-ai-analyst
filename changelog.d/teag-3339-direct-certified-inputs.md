### Changed
- **A per-reader report whose certified queries read MCP inputs now opens in one request** when the
  `artifact_live_direct` switch is on, instead of a refresh. The inputs are fetched with the reader's own
  sign-in inside that request, an identical input call of two queries goes out once, and the reader's access,
  the certification and the connection are checked again before the rows are sent; nothing is kept for the
  reader on the server. A refused input refuses only its own query, with the same reason a refresh gives. A
  transient input failure shows the failure instead of the earlier numbers, and these numbers show no
  verification chip on the direct path yet. Reports over MCP fetches still refresh. See
  [Artifacts](/documentation/artifacts).
