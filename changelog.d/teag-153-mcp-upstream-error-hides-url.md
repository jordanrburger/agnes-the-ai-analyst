### Fixed
- **A failed MCP passthrough call no longer shows the upstream source's address
  to a non-admin.** When the upstream MCP server fails (an expired token, a
  refused connection, a JSON-RPC error), the REST passthrough 502 and the tool
  error on the SSE and Streamable HTTP transports now name the source instead
  of its configured url, origin or host, and keep the error type and message
  ("401 Unauthorized", the upstream's own error text). An agent session counts
  as a non-admin, except an admin's own default chat agent. Admins still see
  the full detail, and the server log keeps it for everyone.
