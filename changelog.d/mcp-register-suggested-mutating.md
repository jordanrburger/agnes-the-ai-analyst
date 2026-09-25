### Fixed
- **`agnes admin mcp source register-suggested` no longer registers write
  tools as reads.** It stored every tool with `mutating` unset (so `false`),
  which let a write the name heuristic misses (for example Linear's
  `save_comment`) be called without an `allow_mutating` grant. `mutating` now
  follows the upstream's `readOnlyHint` the way the web builder does: only a
  tool the server declares read-only is non-mutating. The classify endpoint
  (`POST /api/admin/mcp-sources/{id}/classify`) returns each tool's
  `read_only` for this. Re-running the command skips tools that are already
  registered instead of aborting on the first `409`.
- **`agnes admin mcp source introspect` shows the real MUTATING column.** It
  read a key the endpoint never returns and printed `no` for every tool. It
  now shows `yes`, `no` or `unmarked` from the tool's `readOnlyHint`.

### Added
- **`register-suggested --include-mutating`** also registers the write-named
  tools the classifier skips (`create_*`, `update_*`, …) as mutating
  passthrough tools, so a coding agent's `create_pull_request` can be
  registered from the CLI.
