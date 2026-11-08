### Added
- **MCP sources get a display name people see, apart from their technical name.**
  An admin adds a source as `Keboola CRM` instead of having to type
  `keboola_crm`: the technical name that names the source's tables and tools is
  made from the display name (`keboola_crm_2` when taken) and does not change
  when the source is renamed under Advanced settings, which now shows the
  technical name read-only. Source lists, the source page, My connections, the
  Library and chat connection cards show the display name. From the command
  line, `agnes admin mcp source add --display-name "Keboola CRM"`; the API
  takes `display_name` on create and update and still accepts an explicit
  `name`. Behind the `mcp_display_names` switch, off by default; the display
  name is stored on Postgres-backed instances only.
