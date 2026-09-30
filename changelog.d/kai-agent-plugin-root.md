### Fixed
- **A plugin's own files now reach a chat that runs on the `kai-agent`
  provider.** Only a plugin's skills, agents and slash commands used to arrive
  there, so a skill that calls a script kept beside them (`scripts/…` at the
  plugin root) or an executable in the plugin's `bin/` failed with "file not
  found". The whole plugin tree now rides the workspace archive under
  `.claude/agnes-marketplace/plugins/<name>/`, `${CLAUDE_PLUGIN_ROOT}` in a
  skill, command or agent resolves to that path, every skill ends with a line
  naming its plugin root, and `bin/` directories are on the session `PATH`.
  See `docs/cloud-chat.md` → *Marketplace plugins in a chat session*.
- **The bundled workspace `.claude/settings.json` loads on the `kai-agent`
  provider again.** Its `$schema` value was one Claude Code 2.1.159 (the CLI
  that engine bundles) rejects, and that CLI then ignores the whole file, so no
  hook registered from it and no plugin MCP server was approved. The file now
  names the schema every supported CLI version accepts. An operator's own
  workspace template needs the same `$schema` line.
