### Fixed
- **`agnes update` no longer rewrites workspace files that did not change.** A run with nothing new
  leaves `.claude/settings.json`, `.claude/rules/agnes_memory.md` and the Agnes slash commands in
  `.claude/commands/` untouched, so file watchers and hooks see only real changes. The notes file
  keeps its owner-only permissions: a wrong mode is fixed without rewriting the file. Each
  `.claude/agnes/update.log` entry now also carries `started`, the UTC time the run began, next to
  `ts`, when it finished, so a write can be traced to the run that made it.
