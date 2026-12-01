### Internal
- **Every linked worktree gets its own `.venv` instead of a link to the main
  checkout's.** `scripts/dev/worktree-link-shared.sh`, run by the
  `SessionStart` hook, now syncs a venv from `uv.lock` in a worktree that has
  none and replaces an existing link to the main checkout's venv. A shared venv
  has one editable install, so a `uv sync` in any worktree made every other
  worktree import its source. `.env`, `user/` and `data/` stay shared.
