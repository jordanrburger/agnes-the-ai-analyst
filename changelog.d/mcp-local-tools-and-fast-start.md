### Added
- **The `agnes` stdio MCP server covers local data the way the CLI does.** New
  tools `snapshot_create` (with `estimate`), `snapshot_list`, `snapshot_drop`,
  `disk_info` and `skills_show`; `query` takes `scope="auto"|"local"|"server"`
  (default unchanged: server-side). The server answers `initialize` without
  loading the whole CLI first (about 0.5 s cold on macOS and Linux), and
  `agnes` commands now work behind a proxy that sets both an HTTP proxy and a
  SOCKS `ALL_PROXY`.
- `glossary_get` on the server's MCP surface (the counterpart of
  `agnes glossary show`); the catalog's `fetch_via` hint names tools instead
  of CLI commands when an MCP client asks.
- Two switches, both off by default: `features.claude_http_mcp` and
  `features.mcp_fast_start_windows`, advertised to the CLI in the
  `X-Agnes-Accepts` header; `agnes update` stores what the server advertises.
  Nothing reads the first one yet.

### Fixed
- Overwriting a snapshot (`agnes snapshot create --force`, `agnes snapshot
  refresh`) no longer truncates the existing file before the new one is
  complete: a failed or interrupted write leaves the previous snapshot intact,
  and a query running meanwhile never reads a partial file.
- `agnes snapshot drop` and `agnes snapshot refresh` refuse a name that is not
  a snapshot identifier, so a crafted name can no longer reach a file outside
  the snapshot folder.

### Internal
- `tests/test_instruction_surface_parity.py` fails when the instructions tell
  an agent to run an `agnes …` command that has no MCP counterpart.
