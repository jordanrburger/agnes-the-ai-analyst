#!/usr/bin/env bash
# Post-edit quality gate on the single file just edited: for Python, ruff
# fix/format (blocking) + mypy (advisory); for TypeScript under web/, eslint
# --fix (blocking) + prettier --write + tsc (advisory); for a template or
# design-system CSS, the design-system contract tests (blocking). Invoked by
# Claude Code's PostToolUse hook (.claude/settings.json) after
# Edit/Write/MultiEdit. Reads the tool-input JSON from stdin (Claude Code hook
# contract).
#
# Exit 0 = continue. Non-zero = Claude sees the failure as a tool result and must
# address it before its next action. mypy is advisory and never blocks (mirrors
# CI's continue-on-error posture). Missing tools are skipped, not errors.
#
# Manual debug:
#   echo '{"tool_input":{"file_path":"src/db.py"}}' | scripts/post-edit-quality.sh
#   echo '{"tool_input":{"file_path":"app/web/templates/home.html"}}' | scripts/post-edit-quality.sh
#   echo '{"tool_input":{"file_path":"web/src/main.tsx"}}' | scripts/post-edit-quality.sh
set -euo pipefail

PAYLOAD="$(cat)"

FILE_PATH="$(printf '%s' "$PAYLOAD" \
    | python3 -c 'import json,sys; print(json.load(sys.stdin).get("tool_input",{}).get("file_path",""))' \
    2>/dev/null || true)"

[ -z "$FILE_PATH" ] && exit 0
KIND=""
case "$FILE_PATH" in
    # Generated and checked in: the generator owns the formatting, and both
    # files opt out of the linter in their own header.
    */routeTree.gen.ts|*/schema.d.ts) exit 0 ;;
    *.py) KIND=py ;;
    */app/web/templates/*.html|app/web/templates/*.html) KIND=ui ;;
    */app/web/static/css/*.css|app/web/static/css/*.css) KIND=ui ;;
    # Each pattern needs its repository-relative twin: the hook is also invoked
    # with a path like `web/src/main.tsx`, which no `*/web/...` pattern matches
    # (the leading `*` requires at least a `/`). The template/CSS lines above
    # already pair them; these did not, so relative TypeScript edits silently
    # skipped eslint and prettier.
    */web/src/*.ts|web/src/*.ts|*/web/src/*.tsx|web/src/*.tsx) KIND=ts ;;
    */web/gates/*.ts|web/gates/*.ts|*/web/*.ts|web/*.ts) KIND=ts ;;
    *) exit 0 ;;
esac
[ -f "$FILE_PATH" ] || exit 0

# Run from the repo root when the file is in a git repo (so pyproject.toml config
# applies); otherwise fall back to the file's directory.
REPO_ROOT="$(git -C "$(dirname "$FILE_PATH")" rev-parse --show-toplevel 2>/dev/null || true)"
cd "${REPO_ROOT:-$(dirname "$FILE_PATH")}"

FAILED=0

# Template / design-system CSS edits: run the design-system contract guards
# (tests/test_design_system_contract.py — raw #hex, bare :root{}, var(--primary),
# .container:has() opt-outs, legacy base.html). Blocking like ruff: exit 2
# surfaces the failing assertion to the editor. Skipped when no pytest is found.
if [ "$KIND" = "ui" ]; then
    if [ -x ".venv/bin/pytest" ]; then PYTEST=(.venv/bin/pytest)
    elif command -v pytest >/dev/null 2>&1; then PYTEST=(pytest)
    else echo "post-edit: pytest not found; skipping design-system contract" >&2; exit 0; fi
    # `timeout` is GNU coreutils — absent on a stock macOS (`gtimeout` via
    # Homebrew). Use whichever exists; run unbounded when neither does. The
    # `${TIMEOUT[@]+...}` form is not decoration: under `set -u`, bash 3.2 —
    # which is what /usr/bin/env bash finds on a stock macOS — treats plain
    # "${TIMEOUT[@]}" on an EMPTY array as an unbound variable and aborts, so
    # the unbounded branch would fail every template edit on the machines that
    # are exactly the ones lacking `timeout`.
    TIMEOUT=(); for t in timeout gtimeout; do command -v "$t" >/dev/null 2>&1 && { TIMEOUT=("$t" 180); break; }; done
    if ! OUT="$(${TIMEOUT[@]+"${TIMEOUT[@]}"} "${PYTEST[@]}" tests/test_design_system_contract.py -q -x -p no:cacheprovider -p no:randomly 2>&1)"; then
        echo "post-edit: design-system contract failed after editing $FILE_PATH" >&2
        printf '%s\n' "$OUT" | tail -25 >&2
        exit 2
    fi
    exit 0
fi

if [ "$KIND" = "ts" ]; then
    # The toolchain lives in web/, not in the venv, and it is not installed on a
    # checkout that has only ever run the Python side. Say how to enable it
    # rather than failing an edit over a missing optional dependency.
    if [ ! -d web/node_modules ]; then
        echo "post-edit: web/node_modules missing — run 'pnpm --dir web install' to lint TypeScript on edit" >&2
        exit 0
    fi
    # eslint/prettier resolve their config from web/, so hand them a path
    # relative to web/ rather than to the repo root.
    REL="${FILE_PATH#"$PWD"/}"
    REL="${REL#web/}"
    if ! pnpm --dir web exec eslint --fix --max-warnings=0 "$REL"; then
        echo "post-edit: eslint found unresolved issues in $FILE_PATH" >&2
        FAILED=1
    fi
    pnpm --dir web exec prettier --log-level warn --write "$REL" >/dev/null || true
    # Advisory, like mypy: tsc has no single-file mode that still sees the
    # project's types, so this is the whole project, trimmed to the first hits.
    pnpm --dir web exec tsc --noEmit 2>&1 | head -10 || true
    # Advisory nudge toward the archetype patterns: a route file that grew its
    # own table or page-header markup instead of composing web/src/patterns/
    # is exactly what the archetype guard test catches, but this nudge is
    # cheaper than waiting for that test to fail. Never blocks.
    case "$FILE_PATH" in
        */web/src/routes/*|web/src/routes/*)
            if grep -qE '<table|page-header|modal-backdrop|data-table-wrap' "$FILE_PATH"; then
                echo "post-edit: route file has table/header/modal markup -- compose an archetype from web/src/patterns/ instead (see .claude/rules/frontend-patterns.md)" >&2
            fi
            ;;
    esac
    [ "$FAILED" -ne 0 ] && exit 2
    exit 0
fi

# Locate ruff: prefer the venv, then PATH, then uv.
if [ -x ".venv/bin/ruff" ]; then
    RUFF=(.venv/bin/ruff)
elif command -v ruff >/dev/null 2>&1; then
    RUFF=(ruff)
elif command -v uv >/dev/null 2>&1; then
    # --frozen: run against the lock as committed, never rewrite it (a lock
    # behind pyproject.toml is CI's `lock-check` finding, not a hook side effect).
    RUFF=(uv run --frozen --quiet ruff)
else
    RUFF=()
fi

if [ "${#RUFF[@]}" -gt 0 ]; then
    if ! "${RUFF[@]}" check --fix --quiet "$FILE_PATH"; then
        echo "post-edit: ruff found unresolved issues in $FILE_PATH" >&2
        FAILED=1
    fi
    "${RUFF[@]}" format --quiet "$FILE_PATH" || true
else
    echo "post-edit: ruff not found; skipping lint/format" >&2
fi

# mypy: advisory only. Never blocks. Skipped if not installed.
if [ -x ".venv/bin/mypy" ]; then
    MYPY=(.venv/bin/mypy)
elif command -v mypy >/dev/null 2>&1; then
    MYPY=(mypy)
else
    MYPY=()
fi

if [ "${#MYPY[@]}" -gt 0 ]; then
    MYPY_OUTPUT="$("${MYPY[@]}" --ignore-missing-imports --no-error-summary "$FILE_PATH" 2>&1 || true)"
    if [ -n "$MYPY_OUTPUT" ]; then
        printf '%s\n' "$MYPY_OUTPUT" | head -10 >&2
    fi
fi

# Exit 2 on a ruff failure: per the Claude Code hooks contract, a PostToolUse
# exit 2 surfaces stderr to Claude (model-visible) so it sees and fixes the
# issue. The tool already ran, so this is feedback, not a block. exit 0 = clean.
[ "$FAILED" -ne 0 ] && exit 2
exit 0
