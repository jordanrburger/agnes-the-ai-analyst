#!/usr/bin/env bash
# Link a linked git worktree's shared local state back to the main checkout.
#
# Usage:
#   scripts/dev/worktree-link-shared.sh <worktree-dir>
#
# Symlinks .venv, .env, user/ and data/ from the main checkout (resolved via
# `git rev-parse --git-common-dir`, so it works for .worktrees/<slug> made by
# worktree-spawn.sh and for .claude/worktrees/<name> made by Claude Code alike).
#
# Idempotent and non-destructive: a target that already exists in the worktree
# -- a real directory, a file, or any symlink, even a dangling one -- is left
# untouched, and a target the main checkout does not have is skipped. Running
# it in the main checkout itself is a no-op.
#
# The linked state is single-writer (DuckDB): don't run `agnes pull`,
# `agnes push` or migrations from two worktrees at once.

set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "usage: $0 <worktree-dir>" >&2
  exit 2
fi

WT_DIR="$(cd "$1" && pwd -P)"

GIT_DIR="$(git -C "$WT_DIR" rev-parse --path-format=absolute --git-dir)"
COMMON_DIR="$(git -C "$WT_DIR" rev-parse --path-format=absolute --git-common-dir)"

# The main checkout itself: nothing to link to.
[[ "$GIT_DIR" == "$COMMON_DIR" ]] && exit 0

# A bare repository's worktrees have no main checkout to share state with.
if [[ "$(basename "$COMMON_DIR")" != ".git" ]]; then
  echo "worktree-link-shared: $COMMON_DIR is not a checkout's .git; nothing to link" >&2
  exit 0
fi
MAIN_DIR="$(cd "$(dirname "$COMMON_DIR")" && pwd -P)"

for target in user .venv .env data; do
  if [[ -e "$WT_DIR/$target" || -L "$WT_DIR/$target" ]]; then
    continue
  fi
  if [[ -e "$MAIN_DIR/$target" ]]; then
    ln -s "$MAIN_DIR/$target" "$WT_DIR/$target"
    echo "  linked $target"
  fi
done
