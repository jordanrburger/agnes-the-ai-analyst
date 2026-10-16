### Fixed
- **An MCP client disconnecting from `/api/mcp/sse` no longer logs an
  unhandled server error.** When the SSE stream ended, the MCP SDK's route sent
  a second, empty HTTP response after the stream had already started; the
  app's HTTP middleware rejected it and logged `AssertionError: Unexpected
  message` as an unhandled exception on every disconnect. Both MCP transports
  (`/api/mcp/sse` and `/api/mcp/http`) now forward only the first response of a
  request to the client.
