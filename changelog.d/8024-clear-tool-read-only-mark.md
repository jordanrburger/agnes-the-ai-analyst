### Added
- **Admins can take back a tool's read-only mark without making the tool
  mutating.** `PUT /api/admin/mcp-tools/{tool_id}` accepts `admin_read_only`:
  `false` clears the mark and leaves `mutating` as it is, so everyone the tool
  is granted to can still call it. Chat on the `claude-code` and `copilot`
  harnesses then no longer skips the approval card because of the mark (a
  request another grant covers still runs without one), a workflow `tool.read`
  step with it is refused (`tool_not_readable`) and a workflow activated while
  it was marked stops with `tool_changed` until the tool is marked again; the
  kai engine follows `mutating` only and does not change. `true` sets the mark and
  is refused with `409` for a mutating tool. A request with only `mutating` sets the mark as before. The tool list
  and detail return `admin_read_only`, the `mcp_tool.update` audit row records
  its before and after, and `agnes admin mcp tool update <tool_id>` takes
  `--read-only` / `--no-read-only` while `agnes admin mcp tool list` shows a
  `READ_ONLY` column. Against a server from before this change the two flags
  stop with an error and change nothing. The mark needs the Postgres app-state backend; on DuckDB
  the field answers `501 requires_postgres_backend`.
