#!/usr/bin/env bash
# Blocking type check over the "typed core" — the modules that must stay
# mypy-clean so `typing.assert_never` actually enforces something.
#
# Why a curated list rather than the whole tree: the repo-wide mypy step in
# ci.yml is advisory (`|| true` + continue-on-error) because the tree has
# never been type-clean, and making it blocking would mean fixing years of
# backlog first. But an advisory type checker cannot enforce exhaustiveness:
# a dispatch that loses an arm produces an error nobody reads. This list is
# the subset where the check DOES block, so exhaustive dispatch over a
# declared enum is a real guarantee instead of a convention.
#
# The gate rides the test suite (tests/test_exhaustiveness_gate.py) so it
# lands on the already-required `test` check without a branch-protection
# change. Run it directly while working:
#
#     scripts/typecheck-core.sh
#
# Adding a module here is the ratchet: it must be clean when you add it, and
# it stays clean afterwards.

set -euo pipefail

cd "$(dirname "$0")/.."

# --- the typed core --------------------------------------------------------
# Keep this list the single source of truth; the test reads it from here.
CORE_MODULES=(
    connectors/keboola/storage_api.py
)

# Locate mypy: prefer the venv, then PATH, then uv (mirrors
# scripts/post-edit-quality.sh so both agree on which mypy runs).
if [ -x ".venv/bin/mypy" ]; then
    MYPY=(.venv/bin/mypy)
elif command -v mypy >/dev/null 2>&1; then
    MYPY=(mypy)
elif command -v uv >/dev/null 2>&1; then
    # --frozen: never rewrite uv.lock from a typecheck run (see post-edit-quality.sh).
    MYPY=(uv run --frozen --quiet mypy)
else
    echo "typecheck-core: mypy not found. Install the dev extra:" >&2
    echo "    uv sync --frozen --extra dev" >&2
    exit 127
fi

if [ "${1:-}" = "--list" ]; then
    printf '%s\n' "${CORE_MODULES[@]}"
    exit 0
fi

echo "typecheck-core: checking ${#CORE_MODULES[@]} module(s)"
# --follow-imports=silent: mypy still READS every import (so the types the
# core module depends on are real, and `assert_never` still sees the full
# enum), but it reports errors only for the modules named above.
#
# Without it the gate judged whatever its subject happened to import. That
# graph is not a property of the typed core: adding one import to a core
# module pulled ~20 unrelated files into the verdict and failed CI on errors
# in `app/coordination/redis_backend.py`, `src/net/ssrf_safe_client.py` and
# others nobody had touched (2026-09-18, PR #2647). It also made the gate's
# result depend on how far imports RESOLVED, which differs between a local
# checkout and CI — the same command passed locally and failed there.
#
# The script announces "checking N module(s)"; this makes that true.
"${MYPY[@]}" "${CORE_MODULES[@]}" --ignore-missing-imports --follow-imports=silent
