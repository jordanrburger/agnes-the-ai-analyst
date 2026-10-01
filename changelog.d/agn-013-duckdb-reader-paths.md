### Fixed
- **Turning a chat upload into a table no longer splices the file path into
  SQL.** The path is passed to DuckDB as a bound parameter, and only a local
  file inside the workspace's uploads folder is accepted. A path that leaves
  the folder through a symlink, or a URL, is refused with 400 before DuckDB
  is opened. Jira views now quote their parquet path through the shared
  `quote_literal` helper, so a data directory whose path contains an
  apostrophe no longer breaks the view.
- **Re-uploading a file as a table under a name that already exists replaces
  the table.** It used to fail, because DuckDB refuses `DROP VIEW` on a
  table.
