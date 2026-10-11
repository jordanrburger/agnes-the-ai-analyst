### Fixed

- Codex hooks check and background worker timeouts no longer crash on Windows: process-group handling now uses `CREATE_NEW_PROCESS_GROUP` and `taskkill /T /F` there instead of the POSIX-only `os.killpg`.
- The Codex `http_headers_helper` is written with Windows quoting on Windows (unquoted without spaces, double-quoted with), so Codex can run it and `agnes update` stops rewriting it.
- The Codex stdio MCP server now exposes `catalog`, `schema` and `describe`, so Codex can list and inspect tables without shelling out.
- The Codex skills kit links `.agents/skills/*` with directory junctions (copies as a last resort) on Windows, where standard users cannot create symlinks.
- `claude mcp get/add/remove` calls made by `agnes global enable` wait up to 120 s each and `get` retries once on timeout; an MCP entry that still cannot be verified now fails the `mcp` stage and the exit code instead of passing silently.
- The Claude HTTP MCP `headersHelper` is quoted per platform like the Codex one (shared helper), so it also works on Windows.
- `agnes global disable` bounds its Claude MCP removal to 120 s, and Windows worker timeouts now end the whole process tree before the worker itself.
