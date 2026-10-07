### Fixed
- **Local queries through the `agnes` MCP server work again in a CLI install.**
  `query_local`, and `query` with `scope="local"` or `"auto"`, failed with
  "No module named 'sqlglot'": the helper they call had moved into a module
  that needs a library only the server installs. The helper now lives in a
  module the CLI can import.

### Internal
- `tests/test_cli_only_install.py` imports the CLI and runs the local MCP tools
  with every server-only dependency blocked, so a command that starts to need
  one fails in CI instead of on an analyst's laptop.
