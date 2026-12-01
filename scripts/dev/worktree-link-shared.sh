#!/usr/bin/env bash
# Link a linked git worktree's shared local state back to the main checkout.
#
# Usage:
#   scripts/dev/worktree-link-shared.sh <worktree-dir>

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

for target in user .env data; do
  if [[ -e "$WT_DIR/$target" || -L "$WT_DIR/$target" ]]; then
    continue
  fi
  if [[ -e "$MAIN_DIR/$target" ]]; then
    ln -s "$MAIN_DIR/$target" "$WT_DIR/$target"
    echo "  linked $target"
  fi
done

VENV="$WT_DIR/.venv"
PENDING="$GIT_DIR/agnes-venv-sync-pending"
[[ -f "$WT_DIR/uv.lock" ]] && command -v uv >/dev/null || exit 0

if [[ -L "$VENV" && "$(readlink "$VENV")" == "$MAIN_DIR/.venv" ]]; then
  rm "$VENV"
  echo "  unlinked .venv"
fi

if [[ ! -e "$VENV" && ! -L "$VENV" ]] || [[ -f "$PENDING" && -d "$VENV" && ! -L "$VENV" ]]; then
  touch "$PENDING"
  (
    cd "$WT_DIR"
    env -u VIRTUAL_ENV -u UV_PROJECT_ENVIRONMENT \
      uv sync --frozen --quiet --extra dev --extra server --extra extraction --extra session-analysis
  ) >&2
  rm -f "$PENDING"
  echo "  created .venv"
fi
