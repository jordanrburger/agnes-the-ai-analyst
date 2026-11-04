### Fixed
- **The MCP `query` tool now says up front that statements run on DuckDB.** Its
  short description asks for DuckDB SQL, so agents stop writing functions
  DuckDB lacks, such as `IIF`; a statement over remote BigQuery or Databricks
  tables only still uses that engine's dialect, named by `sql_flavor`.
