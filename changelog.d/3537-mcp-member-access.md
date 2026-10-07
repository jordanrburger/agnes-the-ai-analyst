### Added
- **Enable an MCP server for groups once; their tools appear when people
  connect.** An admin sets Member Access on an MCP source (`PUT
  /api/admin/mcp-sources/{id}/member-access`, or `agnes admin mcp source
  member-access set <src> --group <id>`). Members of those groups see the
  source on My connections and can sign in before any tool is registered.
  The first time someone connects (a pasted token or an OAuth sign-in), Agnes
  lists the server's tools under that person's credential, registers the new
  ones and grants them to the groups. Write tools are granted only when the
  admin passes `allow_writes` / `--allow-writes`. Sources without Member
  Access behave as before. Postgres app-state only; the DuckDB backend
  answers a typed 501. Design:
  `docs/superpowers/specs/2026-10-06-mcp-enable-then-connect-design.md`.
