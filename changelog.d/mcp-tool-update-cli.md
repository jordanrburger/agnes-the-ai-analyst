### Added
- `agnes admin mcp tool update <tool_id>` changes a registered MCP tool's `mutating` flag (`--mutating/--no-mutating`), description (`--description` or `--description-file`) or input schema (`--input-schema`) in place, so grants and the stored schema are no longer lost to a delete and re-register.

### Fixed
- The `mcp_tool.update` audit record now names the changed fields and records the before and after of `mutating`, which it previously omitted.
