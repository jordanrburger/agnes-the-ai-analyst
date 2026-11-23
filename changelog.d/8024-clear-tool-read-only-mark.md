### Added
- **Admins can take back a tool's read-only mark without making the tool
  mutating.** `PUT /api/admin/mcp-tools/{tool_id}` accepts `admin_read_only`:
  `false` clears the mark and leaves `mutating` as it is, so the tool asks for
  an approval again in chat and workflows while everyone it is granted to can
  still call it; `true` sets the mark and is refused with `409` for a mutating
  tool. A request with only `mutating` sets the mark as before. The tool list
  and detail return `admin_read_only`, the `mcp_tool.update` audit row records
  its before and after, and `agnes admin mcp tool update <tool_id>` takes
  `--read-only` / `--no-read-only` while `agnes admin mcp tool list` shows a
  `READ_ONLY` column. The mark needs the Postgres app-state backend; on DuckDB
  the field answers `501 requires_postgres_backend`.
