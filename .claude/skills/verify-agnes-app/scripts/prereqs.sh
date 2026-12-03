#!/usr/bin/env bash
set -euo pipefail

SCRIPTS="$(cd "$(dirname "$0")" && pwd -P)"
ROOT="$(cd "$SCRIPTS/../../../.." && pwd -P)"
INSTALL=0
[[ "${1:-}" == "--install" ]] && INSTALL=1
[[ $# -eq 0 || "$INSTALL" == 1 ]] || { echo "usage: prereqs.sh [--install]" >&2; exit 2; }

source "$SCRIPTS/pg-env.sh"

has_postgres() { command -v initdb >/dev/null && command -v pg_ctl >/dev/null && command -v psql >/dev/null; }
has_uv() { [[ -x "$ROOT/.venv/bin/uvicorn" ]] || command -v uv >/dev/null; }
has_pnpm() { command -v corepack >/dev/null || command -v pnpm >/dev/null; }
has_browser() {
  [[ -d "/Applications/Google Chrome.app" ]] && return 0
  command -v google-chrome >/dev/null && return 0
  compgen -G "$HOME/Library/Caches/ms-playwright/chromium-*" >/dev/null && return 0
  compgen -G "$HOME/.cache/ms-playwright/chromium-*" >/dev/null
}

NAMES=(postgres uv pnpm browser)
fix_of() {
  case "$1" in
    postgres) echo "brew install postgresql@18" ;;
    uv) echo "brew install uv" ;;
    pnpm) echo "brew install node pnpm" ;;
    browser) echo "$ROOT/.venv/bin/python -m playwright install chromium" ;;
  esac
}
needs_of() {
  case "$1" in
    postgres) echo "the local database of the instance" ;;
    uv) echo "creates the Python environment on the first start" ;;
    pnpm) echo "builds the web app" ;;
    browser) echo "screenshots with look.sh" ;;
  esac
}

missing=()
report() {
  missing=()
  for name in "${NAMES[@]}"; do
    if "has_$name"; then echo "prereqs: ok $name"; else
      missing+=("$name")
      echo "prereqs: MISSING $name ($(needs_of "$name")); install with: $(fix_of "$name")"
    fi
  done
}

report
[[ ${#missing[@]} -gt 0 ]] || { echo "prereqs: READY"; exit 0; }
if [[ "$INSTALL" == 0 ]]; then
  echo "prereqs: NOT READY; ask the person, then run: $SCRIPTS/prereqs.sh --install"
  exit 1
fi

for name in "${missing[@]}"; do
  if [[ "$name" == browser ]]; then
    if [[ -x "$ROOT/.venv/bin/python" ]]; then
      echo "prereqs: installing $name"
      "$ROOT/.venv/bin/python" -m playwright install chromium
    else
      echo "prereqs: $name is installed after the first start creates .venv; run prereqs.sh --install again then"
    fi
    continue
  fi
  command -v brew >/dev/null || {
    echo "prereqs: FAILED Homebrew is not installed, so $name cannot be installed here; the person installs Homebrew from https://brew.sh and runs this again" >&2
    exit 1
  }
  echo "prereqs: installing $name"
  $(fix_of "$name")
done

source "$SCRIPTS/pg-env.sh"
report
left=()
for name in "${missing[@]}"; do [[ "$name" == browser && ! -x "$ROOT/.venv/bin/python" ]] || left+=("$name"); done
[[ ${#left[@]} -eq 0 ]] || { echo "prereqs: FAILED still missing: ${left[*]}" >&2; exit 1; }
echo "prereqs: READY"
