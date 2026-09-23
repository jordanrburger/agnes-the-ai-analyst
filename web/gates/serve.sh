#!/usr/bin/env bash
# Start / stop the dev-mode Agnes server the frontend gates run against.
#
#   web/gates/serve.sh start   # LOCAL_DEV_MODE=1 uvicorn on :8000, waits for /api/health
#   web/gates/serve.sh stop
#   web/gates/serve.sh url     # prints the base URL the gates should use
#
# LOCAL_DEV_MODE seeds the dev user as an admin at startup, so every admin page
# renders without minting a cookie. A fresh DATA_DIR per start keeps the two
# sides of a comparison in the same (empty) state. Resolves uvicorn from the
# ACTIVATED virtualenv first ($VIRTUAL_ENV), then $ROOT/.venv, then PATH: a git
# worktree can carry a .venv of its own that is not the one you activated, and
# CI installs into the system interpreter with no .venv at all.
#
# Every off-by-default PAGE switch is turned on: with a switch off the router
# answers its pages with a 302 to `/`, Playwright follows it, and the gate
# would audit the home page under the gated route's name. `assertLanded`
# (lib/render.ts) fails on any such redirect, so a new switch shows up here as
# a red gate naming the route — add the variable below, or `skip` the page
# with a reason (a Postgres-only page on this DuckDB-backed server, say).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="$ROOT/web/gates/output"
PORT="${AGNES_GATES_PORT:-8000}"
PIDFILE="$OUT/uvicorn.pid"
LOG="$OUT/uvicorn.log"
DATA="${AGNES_GATES_DATA_DIR:-$OUT/data}"

if [ -n "${VIRTUAL_ENV:-}" ] && [ -x "$VIRTUAL_ENV/bin/uvicorn" ]; then
  UVICORN="$VIRTUAL_ENV/bin/uvicorn"
elif [ -x "$ROOT/.venv/bin/uvicorn" ]; then
  UVICORN="$ROOT/.venv/bin/uvicorn"
else
  UVICORN="uvicorn"
fi

running() { [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; }

case "${1:-}" in
  start)
    if running; then echo "gates server already running (pid $(cat "$PIDFILE"))"; exit 0; fi
    rm -rf "$DATA"; mkdir -p "$OUT" "$DATA"
    (
      cd "$ROOT"
      LOCAL_DEV_MODE=1 TESTING=1 \
      AGNES_KNOWLEDGE_DIGESTS_ENABLED=1 AGNES_NEWS_ENABLED=1 AGNES_STUDIO_ENABLED=1 \
      AGNES_AGENT_PROFILES_ENABLED=1 AGNES_MCP_CONNECTOR_UI_ENABLED=1 \
      AGNES_CHAT_ENABLED=1 AGNES_CONTRIBUTE_SKILL_ENABLED=1 AGNES_STORE_MODERATION_ENABLED=1 \
      JWT_SECRET_KEY="${JWT_SECRET_KEY:-$(openssl rand -hex 32)}" DATA_DIR="$DATA" \
      nohup "$UVICORN" app.main:app --host 127.0.0.1 --port "$PORT" >"$LOG" 2>&1 &
      echo $! >"$PIDFILE"
    )
    for _ in $(seq 1 90); do
      if curl -fsS "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; then
        echo "gates server ready on http://127.0.0.1:$PORT"; exit 0
      fi
      sleep 1
    done
    echo "gates server did not become healthy in 90s; tail of $LOG:" >&2
    tail -40 "$LOG" >&2 || true
    exit 1 ;;
  stop)
    if running; then kill "$(cat "$PIDFILE")"; echo "stopped"; fi
    rm -f "$PIDFILE" ;;
  url)
    echo "http://127.0.0.1:$PORT" ;;
  *)
    echo "usage: $0 start|stop|url" >&2; exit 2 ;;
esac
