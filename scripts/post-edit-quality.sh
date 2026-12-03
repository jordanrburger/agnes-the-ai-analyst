#!/usr/bin/env bash
# Post-edit quality gate on the single file just edited: for Python, ruff
# fix/format (blocking) + mypy (advisory); for TypeScript under web/, eslint
# and oxlint --fix (blocking) + oxfmt, with tsc deferred to the Stop hook
# (scripts/dev/web_typecheck.py); for a template or design-system CSS, the
# design-system contract tests (blocking). Invoked by
# Claude Code's PostToolUse hook (.claude/settings.json) after
# Edit/Write/MultiEdit. Reads the tool-input JSON from stdin (Claude Code hook
# contract).
#
# Exit 0 = continue. Non-zero = Claude sees the failure as a tool result and must
# address it before its next action. mypy is advisory and never blocks (mirrors
# CI's continue-on-error posture) and is skipped when absent. ruff is NOT
# skippable: a .py edit with no ruff reachable blocks with "ruff not available",
# never with a lint verdict it could not have produced.
#
# Scope: only files inside $CLAUDE_PROJECT_DIR are checked (a scratch file
# elsewhere is not this repo's code). Tools are looked up in the project's
# .venv, then the main checkout's .venv (a linked worktree without its own
# link -- scripts/dev/worktree-link-shared.sh), then PATH, then `uv run`.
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
    */web/*|web/*) KIND=web ;;
    *) exit 0 ;;
esac
[ -f "$FILE_PATH" ] || exit 0

realpath_of() { python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$1"; }

# Files outside the project (a scratch .py under /tmp, another repo) are not
# this repository's code: its lint config and tools do not apply to them.
PROJECT_DIR=""
if [ -n "${CLAUDE_PROJECT_DIR:-}" ]; then
    PROJECT_DIR="$(realpath_of "$CLAUDE_PROJECT_DIR")"
    case "$(realpath_of "$FILE_PATH")" in
        "$PROJECT_DIR"/*) ;;
        *) exit 0 ;;
    esac
fi

# Run from the repo root when the file is in a git repo (so pyproject.toml config
# applies); otherwise fall back to the file's directory.
REPO_ROOT="$(git -C "$(dirname "$FILE_PATH")" rev-parse --show-toplevel 2>/dev/null || true)"
cd "${REPO_ROOT:-$(dirname "$FILE_PATH")}"
[ -z "$PROJECT_DIR" ] && PROJECT_DIR="$PWD"

# The main checkout behind a linked worktree (its git common dir's parent);
# empty when PROJECT_DIR is itself the main checkout or not a checkout at all.
MAIN_DIR=""
GIT_DIR_ABS="$(git -C "$PROJECT_DIR" rev-parse --path-format=absolute --git-dir 2>/dev/null || true)"
COMMON_DIR_ABS="$(git -C "$PROJECT_DIR" rev-parse --path-format=absolute --git-common-dir 2>/dev/null || true)"
if [ -n "$COMMON_DIR_ABS" ] && [ "$GIT_DIR_ABS" != "$COMMON_DIR_ABS" ] \
        && [ "$(basename "$COMMON_DIR_ABS")" = ".git" ]; then
    MAIN_DIR="$(dirname "$COMMON_DIR_ABS")"
fi

# find_tool NAME -> sets TOOL to the command array, or empty when unavailable.
# Order: project .venv, main checkout .venv, PATH, then `uv run` -- the last
# only when a `--version` probe proves uv can actually spawn it (uv resolves
# the project env, which need not contain dev tools: "Failed to spawn: ruff").
# --frozen: run against the lock as committed, never rewrite it (a lock behind
# pyproject.toml is CI's `lock-check` finding, not a hook side effect).
# The uv probe is NOT side-effect free: `uv run` syncs the whole project into
# the checkout's own .venv (~500 MB), and a worktree holding a real .venv is
# never linked to the main checkout's afterwards. It is reached only when
# neither venv nor PATH has the tool -- the SessionStart link runs first.
find_tool() {
    local name="$1" dir
    TOOL=()
    for dir in "$PROJECT_DIR" "$MAIN_DIR"; do
        if [ -n "$dir" ] && [ -x "$dir/.venv/bin/$name" ]; then
            TOOL=("$dir/.venv/bin/$name"); return 0
        fi
    done
    if command -v "$name" >/dev/null 2>&1; then
        TOOL=("$name"); return 0
    fi
    if command -v uv >/dev/null 2>&1 \
            && uv run --frozen --quiet "$name" --version >/dev/null 2>&1; then
        TOOL=(uv run --frozen --quiet "$name"); return 0
    fi
    return 1
}

FAILED=0

# Template / design-system CSS edits: run the design-system contract guards
# (tests/test_design_system_contract.py — raw #hex, bare :root{}, var(--primary),
# .container:has() opt-outs, legacy base.html). Blocking like ruff: exit 2
# surfaces the failing assertion to the editor. Skipped when no pytest is found.
if [ "$KIND" = "ui" ]; then
    if find_tool pytest; then PYTEST=("${TOOL[@]}")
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

web_tool() { (cd web && "./node_modules/.bin/$1" "${@:2}"); }

if [ "$KIND" = "ts" ]; then
    PENDING="$(git rev-parse --git-path agnes-web-typecheck.pending 2>/dev/null || true)"
    if [ -n "$PENDING" ]; then : > "$PENDING" || true; fi
fi

if [ "$KIND" = "ts" ] || [ "$KIND" = "web" ]; then
    # The toolchain lives in web/, not in the venv, and it is not installed on a
    # checkout that has only ever run the Python side. Say how to enable it
    # rather than failing an edit over a missing optional dependency.
    if [ ! -d web/node_modules ]; then
        echo "post-edit: web/node_modules missing — run 'pnpm --dir web install' to lint TypeScript on edit" >&2
        exit 0
    fi
    REL="$(python3 -c 'import os,sys; print(os.path.relpath(os.path.realpath(sys.argv[1]), os.path.realpath(sys.argv[2])))' "$FILE_PATH" "$PWD")"
    case "$REL" in
        web/*) REL="${REL#web/}" ;;
        *) exit 0 ;;
    esac
    if ! NODE_NEED="$(python3 -c 'import json,re,sys; print(re.search(r"\d+", json.load(open(sys.argv[1]))["engines"]["node"]).group())' web/package.json 2>/dev/null)"; then
        echo "post-edit: web/package.json has no readable engines.node; fix it, then the web checks run again for $FILE_PATH" >&2
        exit 2
    fi
    node_ok() {
        command -v node >/dev/null 2>&1 \
            && [ "$(node -p 'process.versions.node.split(".")[0]' 2>/dev/null || echo 0)" -ge "$NODE_NEED" ]
    }
    if ! node_ok && command -v fnm >/dev/null 2>&1; then
        eval "$(fnm env --shell bash)" >/dev/null 2>&1 || true
        if ! node_ok; then
            for NODE_VERSION in $(fnm list 2>/dev/null | grep -oE 'v[0-9]+\.[0-9]+\.[0-9]+' | sort -t. -k1.2,1nr -k2,2nr -k3,3nr); do
                fnm use --silent-if-unchanged "$NODE_VERSION" >/dev/null 2>&1 && node_ok && break
            done
        fi
    fi
    if ! node_ok; then
        echo "post-edit: node >= $NODE_NEED not found on PATH or in fnm; skipped the web checks for $FILE_PATH" >&2
        exit 0
    fi
fi

if [ "$KIND" = "web" ]; then
    if ! FMT_OUT="$(web_tool oxfmt --no-error-on-unmatched-pattern "$REL" 2>&1)"; then
        printf '%s\n' "$FMT_OUT" | tail -15 >&2
        echo "post-edit: oxfmt could not format $FILE_PATH" >&2
        exit 2
    fi
    exit 0
fi

if [ "$KIND" = "ts" ]; then
    if ! web_tool eslint --fix --max-warnings=0 "$REL"; then
        echo "post-edit: eslint found unresolved issues in $FILE_PATH" >&2
        FAILED=1
    fi
    if ! web_tool oxlint --fix --quiet "$REL"; then
        echo "post-edit: oxlint found unresolved issues in $FILE_PATH" >&2
        FAILED=1
    fi
    if ! FMT_OUT="$(web_tool oxfmt --no-error-on-unmatched-pattern "$REL" 2>&1)"; then
        printf '%s\n' "$FMT_OUT" | tail -15 >&2
        echo "post-edit: oxfmt could not format $FILE_PATH" >&2
        FAILED=1
    fi
    case "$REL" in
        src/*.ts|src/*.tsx)
            set +e
            UX_OUT="$(cd web && node scripts/ux-check-file.ts "$REL" 2>&1)"
            UX_CODE=$?
            set -e
            if [ "$UX_CODE" -eq 2 ]; then
                printf '%s\n' "$UX_OUT" >&2
                FAILED=1
            elif [ "$UX_CODE" -ne 0 ]; then
                echo "post-edit: ux-check skipped ($(printf '%s' "$UX_OUT" | head -1))" >&2
            fi
            ;;
    esac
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

# ruff is mandatory for a project .py file: an unreachable ruff is reported as
# exactly that, so it is fixed at the source instead of read as a lint verdict.
if ! find_tool ruff; then
    echo "post-edit: ruff not available — activate the venv or install dev deps (uv sync --frozen --extra dev)" >&2
    exit 2
fi
RUFF=("${TOOL[@]}")
"${RUFF[@]}" check --fix --extend-select I,UP --exit-zero --quiet "$FILE_PATH" >/dev/null || true
if ! "${RUFF[@]}" check --fix --quiet "$FILE_PATH"; then
    echo "post-edit: ruff found unresolved issues in $FILE_PATH" >&2
    FAILED=1
fi
if ! "${RUFF[@]}" format --quiet "$FILE_PATH"; then
    echo "post-edit: ruff format failed for $FILE_PATH" >&2
    FAILED=1
fi

# mypy: advisory only. Never blocks. Skipped if not installed.
if find_tool mypy; then
    MYPY=("${TOOL[@]}")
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
