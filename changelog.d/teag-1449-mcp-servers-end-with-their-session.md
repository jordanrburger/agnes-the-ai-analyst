### Fixed
- **On Windows, `agnes mcp` servers from closed Claude sessions no longer pile up and block CLI updates.** The
  stdio MCP server now ends a few seconds after the session that started it is gone, also when its stdin stays
  open or a tool call is still running. Before a deferred Windows update gives up on a busy install, it stops
  `agnes mcp` servers whose session has already closed and never touches one whose session is open. When the
  update still has to wait, the status line names what holds the install (for example
  `deferred: held by 2 open sessions`) instead of only saying it will retry, and `agnes version` reports the same
  reason.
