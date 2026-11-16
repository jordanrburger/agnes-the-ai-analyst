### Fixed
- **Graph searches made through MCP are now recorded with their result count.**
  The `graph_search` MCP tool wrote no `graph.search` audit row, so searches by AI
  clients were missing from the audit log and from the fleet export's graph search
  outcome. They are now counted like searches from the web app, the CLI and the REST
  API. The tool description no longer says the graph switch is off by default.
- **The fleet export's graph search outcome counted no searches.** Search audit
  rows carry no result marker and the export took only rows marked `success`, so
  the `graph_reads_daily` table came out empty. It now counts rows with no marker
  as well.
