### Fixed
- **Leaving the package builder to connect a source no longer loses the package.** The table
  picker on `/admin/data-packages/new` offers Register a table and Connect a source again; the
  half-built package comes back afterwards with the tables registered on the way already
  added, as the builder did before it moved to React.
- **A half-built MCP source survives a reload.** `/admin/mcp-sources/new` keeps its connection,
  tools, groups and conversation (never the token) until the source is registered.
