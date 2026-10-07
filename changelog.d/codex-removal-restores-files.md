### Fixed

- Removing the Codex client from a workspace now returns `CLAUDE.md` exactly as it was before Codex was added, including the position of its `@` import lines, unless the instructions were edited in the meantime.
- `agnes global disable --client codex` now takes back the `.agnes/workspace.json` project-root marker when Agnes added it to the Codex user config (a marker you set yourself is kept), and drops `project_root_markers` only when Agnes created the key and `.git` alone would remain. `agnes update` in a remaining Codex workspace adds the marker back.
