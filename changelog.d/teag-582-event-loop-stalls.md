### Fixed
- **Many MCP clients, admin scripts and parallel queries no longer slow down the whole instance.**
  MCP bearer-token checks (Streamable HTTP and SSE), the MCP tool-call audit row and the audit
  safety net's database reads and writes now run off the event loop, and MCP self-calls reuse one
  TLS context instead of building one per call. `POST /api/scripts/run` and
  `POST /api/scripts/{id}/run` run the script off the event loop, so `/api/health` and every other
  request keep answering while a script runs and parallel runs no longer queue. Parallel
  `POST /api/query` calls no longer wait for each other to open the analytics database.
- **A query whose client gives up stops.** `POST /api/query` interrupts a running local or internal
  statement as soon as the client disconnects instead of letting it run until `query.timeout_s`;
  the audit row says `query cancelled because the client disconnected`.
