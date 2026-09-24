### Fixed
- **"Read the app list" on the edit page of an MCP source no longer fails with
  `mcp_tool_not_found`.** The section was reading through `<source>__<tool>`, the
  id the builder gives a tool it registers itself, so it only worked for sources
  registered that way. A source registered with the `agnes admin mcp` CLI or the
  API keeps the id its registrar chose, and editing it now reads through that
  row. The section is offered only for a lister that has a row a read can go
  through. One the page is only adding, one switched on after Register and one
  whose row is disabled have none yet, so they are not offered until the edit
  page has saved them.
- **The apps section follows the Tools toggles.** Switching off the lister it was
  reading through, or re-checking the connection so that the server no longer
  lists it, now moves "Read the app list" to the next lister instead of
  cataloging apps through a tool the admin has just turned off. A lister picked in
  the chooser stays picked, and what was read stays, while that tool is still
  offered.
