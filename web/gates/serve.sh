#!/usr/bin/env bash
# Start / stop the dev-mode Agnes server the frontend gates run against.
#
#   web/gates/serve.sh start   # LOCAL_DEV_MODE=1 uvicorn on :8000, waits for /api/health
#   web/gates/serve.sh stop
#   web/gates/serve.sh url     # prints the base URL the gates should use
#
# LOCAL_DEV_MODE seeds the dev user as an admin at startup, so every admin page
# renders without minting a cookie. A fresh DATA_DIR per start — its own per
# port — keeps the two sides of a comparison in the same (empty) state. Resolves uvicorn from the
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
# Per port, not per checkout: two sessions share this output directory, and with one
# pidfile between them the second `start` reads the first session's live pid, says
# "already running", and leaves its own port with nothing listening on it.
PIDFILE="$OUT/uvicorn-$PORT.pid"
LOG="$OUT/uvicorn-$PORT.log"
# Per port for the same reason, and a sharper one: `start` DELETES this directory to
# put both sides of a comparison in the same empty state. Shared between ports, that
# delete lands on the database of a server that is still running.
DATA="${AGNES_GATES_DATA_DIR:-$OUT/data-$PORT}"
READY_TIMEOUT="${AGNES_GATES_READY_TIMEOUT:-90}"

if [ -n "${VIRTUAL_ENV:-}" ] && [ -x "$VIRTUAL_ENV/bin/uvicorn" ]; then
  UVICORN="$VIRTUAL_ENV/bin/uvicorn"
elif [ -x "$ROOT/.venv/bin/uvicorn" ]; then
  UVICORN="$ROOT/.venv/bin/uvicorn"
else
  UVICORN="uvicorn"
fi

running() { [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; }
port_busy() { (exec 3<>"/dev/tcp/127.0.0.1/$PORT") 2>/dev/null; }
healthy() { curl -fsS "http://127.0.0.1:$PORT/api/health" >/dev/null 2>&1; }

case "${1:-}" in
  start)
    if running; then
      # A live pid is not a usable server: a wedged one, or one whose startup timed out
      # before this guard existed, would be adopted here and the gates would run against
      # a server that never answered. Say so and stop rather than hand it to them.
      if healthy; then echo "gates server already running (pid $(cat "$PIDFILE"))"; exit 0; fi
      echo "pid $(cat "$PIDFILE") is alive on port $PORT but /api/health does not answer." >&2
      echo "Refusing to hand the gates an unhealthy server. Take it down first:" >&2
      echo "  AGNES_GATES_PORT=$PORT web/gates/serve.sh stop" >&2
      exit 1
    fi
    # Adopting a server that is already there is the one failure mode that stays silent:
    # uvicorn would exit on the bind, the health probe below would be answered by the
    # OTHER server, and the gates would screenshot and axe-audit ITS data, ITS switches
    # and ITS session while reporting green about a server this script never configured.
    if port_busy; then
      echo "port $PORT already has something listening on it — refusing to start." >&2
      echo "The gates would measure that server instead of this one. Give this session a" >&2
      echo "port of its own, and point the gates at it:" >&2
      echo "  AGNES_GATES_PORT=8101 web/gates/serve.sh start" >&2
      echo "  AGNES_GATES_BASE_URL=\$(AGNES_GATES_PORT=8101 web/gates/serve.sh url) pnpm --dir web gates" >&2
      exit 1
    fi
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
    PID="$(cat "$PIDFILE")"
    for _ in $(seq 1 "$READY_TIMEOUT"); do
      # Liveness before health, in that order: a healthy answer proves only that SOME
      # server holds the port. If ours is gone, whatever answered is not the one the
      # gates were told to measure, and the honest report is the log it died with.
      if ! kill -0 "$PID" 2>/dev/null; then
        echo "gates server exited before it was healthy; tail of $LOG:" >&2
        tail -40 "$LOG" >&2 || true
        rm -f "$PIDFILE"
        exit 1
      fi
      if healthy; then
        echo "gates server ready on http://127.0.0.1:$PORT"; exit 0
      fi
      sleep 1
    done
    # Take it with us. Left running, it is a live pid that never answers health — which
    # the next `start` would find, and which is the state the guard above exists for.
    echo "gates server did not become healthy in ${READY_TIMEOUT}s; killing pid $PID. Tail of $LOG:" >&2
    kill "$PID" 2>/dev/null || true
    wait "$PID" 2>/dev/null || true
    rm -f "$PIDFILE"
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
