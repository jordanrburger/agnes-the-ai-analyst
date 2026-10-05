### Added
- **`agnes global enable --client codex` sets Codex up next to Claude Code.**
  It installs the user's stack plugins into Codex from the same marketplace
  clone, registers the `agnes` (local data) and `agnes_server` (hosted HTTP)
  MCP servers, writes the data-access rails into `~/.codex/AGENTS.md`, and
  ships the Agnes session hooks as a local plugin the user reviews once with
  `/hooks`. `--cli-access` additionally lets `agnes …` commands reach the
  server from inside the Codex sandbox (`--no-cli-access` and `agnes global
  disable` take back exactly what it added); `--mcp-required` makes Codex wait
  for the `agnes` server. On a machine without Claude Code the command no longer
  asks for it. Without `--client`, behaviour is unchanged: Claude Code only.
- `agnes mcp headers` prints the authorization header for the hosted HTTP MCP,
  so no copy of the token sits in a client's config. Claude Code registers the
  hosted HTTP MCP only when the server has `features.claude_http_mcp` on (off
  by default).
- `agnes global status` and `agnes doctor` report every capability per client.
