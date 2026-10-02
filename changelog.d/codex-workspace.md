### Added
- **`agnes init --client codex` sets a workspace up for Codex.** It adds
  `AGENTS.md` (the workspace instructions, with `CLAUDE.md` reduced to
  `@AGENTS.md` plus its own imports), links the workspace skills under
  `.agents/skills`, and writes a workspace-scoped `.codex/config.toml` that
  lets `agnes …` commands reach the server from a Codex session. On a finished
  Claude workspace it adds the Codex files without `--force` and leaves
  Claude's alone; `--remove-client codex` undoes it and takes back from
  `.codex/config.toml` only what it added. `agnes update` keeps the
  skill links and a generated `AGENTS.md` current.
- The workspace manifest `.agnes/workspace.json` is written only for a
  workspace set up for a client besides Claude Code; a Claude-only workspace
  is unchanged.
- `agnes onboard --client codex` runs the whole setup for Codex: it needs
  `codex` and `git` on PATH instead of `claude`, runs `agnes init --client
  codex`, then `agnes global enable --client codex`, and ends with "restart
  Codex and run `/hooks` once". On an existing Claude workspace it adds the
  Codex files and leaves Claude's alone. Without `--client` it is unchanged.
