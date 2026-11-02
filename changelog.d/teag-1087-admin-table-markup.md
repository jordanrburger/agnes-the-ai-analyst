### Fixed
- `agnes admin mcp`, `agnes admin skills` and `agnes admin sharepoint` table
  cells and titles, and the SharePoint provider-limit banner, now print
  server-supplied text verbatim: square brackets are no longer eaten as Rich
  markup, and control characters (ESC, OSC, C1) show as `\uXXXX` instead of
  reaching the terminal.
