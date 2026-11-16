### Added
- **Choose a table's source connection.** With the new `Choose a table's connection` setting on in Instance settings (off by default), the Edit panel of a Keboola table on Admin > Tables has a **Source connection** field and its **Test connection** checks the connection you picked; the MCP tool `admin_register_table` takes a `connection_id`, and the new MCP tool `admin_update_table` edits a registered table (most of the fields `agnes admin update-table` takes).

### Fixed
- `agnes admin update-table --connection-id=` (empty value) now returns a table to the default connection instead of failing with 400.
