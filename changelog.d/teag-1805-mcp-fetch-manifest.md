### Added
- **An artifact's `queries.json` can declare MCP tool fetches, behind the
  `artifact_mcp_live_data` switch (off by default).** A top-level `fetches`
  list names an MCP source, a tool on the new admin list
  `artifacts.mcp_fetch_tools`, its arguments (with `$relative_date` and
  `$concat` values), the path to its rows and typed columns, and SQL queries
  marked `"over": "fetches"` read only those fetches. A fetch is admitted only
  for a read-only, enabled passthrough tool of a source where each person signs
  in with their own account, with its arguments checked against the tool's
  inputs. Fetches need the viewer data mode (`409 fetch_needs_viewer_mode`),
  are part of the version's code review, and are refused with
  `422 fetches_disabled` while the switch is off. New limits under
  `artifacts.limits` (`max_fetches_per_artifact`, `max_fetch_pages`,
  `max_fetch_rows`, `max_fetch_bytes`, `max_fetch_run_bytes`,
  `max_fetch_calls_per_day`) are editable in Server settings. Running the
  fetches ships in a later release; until then a query over fetches answers
  `fetch_execution_unavailable`.
