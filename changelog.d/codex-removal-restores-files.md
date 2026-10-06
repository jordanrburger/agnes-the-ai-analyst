### Fixed

- Removing the Codex client from a workspace now returns `CLAUDE.md` exactly as it was before Codex was added, including the position of its `@` import lines, unless the instructions were edited in the meantime.
- `agnes global disable --client codex` now takes back the `.agnes/workspace.json` project-root marker Agnes added to the Codex user config, and drops `project_root_markers` entirely when only Codex's default `.git` would remain.
