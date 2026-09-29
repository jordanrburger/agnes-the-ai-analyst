### Internal

- **Codex now reads the same development kit as Claude Code.** `AGENTS.md` is a
  symlink to `CLAUDE.md`, `scripts/dev/sync_codex_kit.py` generates the Codex
  skills and agents from `.claude/`, and `tests/test_codex_kit.py` fails when
  they drift. Codex hooks run the existing worktree-link and post-edit quality
  scripts and add path rules to the context before an edit. Setup and known
  gaps: `docs/codex-development.md`.
