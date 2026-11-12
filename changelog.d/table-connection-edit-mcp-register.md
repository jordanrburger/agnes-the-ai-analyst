### Fixed
- Registering a table over MCP can now name a source connection (`connection_id`), so a table from a non-default Keboola project can be registered.
- New MCP tool `admin_update_table` edits a registered table, the same fields as `agnes admin update-table`, including pinning it to another connection.
- Editing a Keboola table on Admin → Tables now lets an admin choose which connection it is read from, and Test connection tests the chosen one.
- `agnes admin update-table --connection-id=` (empty value) now returns a table to the default connection instead of failing with 400.
