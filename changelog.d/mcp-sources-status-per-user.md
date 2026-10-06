### Fixed

- The MCP sources list on `/admin/mcp-sources` shows a source as Connected only when it has enabled tools and a usable credential, and a source where each person signs in with their own token shows "Per user" instead. Both the React and the classic page agree.
- Adding a tool that is already registered on the same source no longer turns on a disabled registration that wraps a different upstream tool or a materialization.
