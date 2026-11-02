### Fixed
- **`agnes update` installs stack plugins missing from the workspace.** When the marketplace had no new
  content, the `marketplace` step only re-enabled the stack's plugins in `.claude/settings.json` and
  reported `enabled` or `ok`, even when Claude Code had none of them installed (for example after
  `agnes refresh-marketplace --bootstrap` ran without `claude` on `PATH`). It now compares the local
  manifest with the plugins installed in the workspace and, when any is missing, outdated or no longer in
  the stack, registers the marketplace with Claude Code if needed and reconciles, reporting `reconciled`
  or `error` with the reason.
