### Fixed
- **"Read the app list" on the edit page of an MCP source no longer fails with
  `mcp_tool_not_found`.** The section was reading through `<source>__<tool>`, the
  id the builder gives a tool it registers itself, so it only worked for sources
  registered that way. A source registered with the `agnes admin mcp` CLI or the
  API keeps the id its registrar chose, and editing it now reads through that
  row. A lister the edit is only adding, and so has no row yet, no longer offers
  the section until Save has registered it.
