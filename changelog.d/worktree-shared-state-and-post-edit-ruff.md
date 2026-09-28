### Internal
- **Claude Code worktrees under `.claude/worktrees/` now share the main
  checkout's `.venv`, `.env`, `user/` and `data/`**, like the ones
  `scripts/dev/worktree-spawn.sh` makes: a `SessionStart` hook runs the new,
  idempotent `scripts/dev/worktree-link-shared.sh`, which links only what is
  missing and never replaces a real directory or file.
- **The post-edit quality hook no longer misreports a missing ruff as lint
  findings.** It checks only files inside the project, finds ruff/mypy/pytest
  in the project's venv, then the main checkout's, then `PATH`, then `uv run`
  (only when a `--version` probe succeeds), and blocks with "ruff not
  available" when none is reachable instead of "ruff found unresolved issues".
