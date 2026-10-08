### Fixed
- A passthrough MCP tool whose input schema is malformed (for example a non-list `required`) is now skipped with a stderr warning instead of hiding every later passthrough tool in `agnes mcp`; the server also leaves such tools out of the passthrough catalog.
