#!/usr/bin/env bash
set -uo pipefail

SCRIPTS="$(cd "$(dirname "$0")" && pwd -P)"
ROOT="$(cd "$SCRIPTS/../../../.." && pwd -P)"
PORT="$("$SCRIPTS/port.sh")"
RUN_DIR="$("$SCRIPTS/port.sh" --run-dir)"
NAMED="AGNES_VERIFY_PORT=$PORT AGNES_VERIFY_RUN_DIR=$(printf %q "$RUN_DIR")"
STOP="$NAMED $SCRIPTS/cleanup.sh"
RELAUNCH="$NAMED AGNES_VERIFY_LAUNCH_MODE=$(cat "$RUN_DIR/launch-mode" 2>/dev/null || echo pinned) $SCRIPTS/start.sh"
BASE="http://127.0.0.1:$PORT"
fail() { echo "doctor: FAIL $*"; exit 1; }

[[ -f "$RUN_DIR/uvicorn.pid" ]] || fail "no $RUN_DIR/uvicorn.pid; this checkout did not launch an instance on port $PORT (start one with $SCRIPTS/start.sh)"
PID="$(cat "$RUN_DIR/uvicorn.pid")"
kill -0 "$PID" 2>/dev/null || fail "launched app process $PID is gone; the last lines of $RUN_DIR/app.log say why; start it again with $RELAUNCH"
LISTENER="$(lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t 2>/dev/null | head -1)"
[[ "$LISTENER" == "$PID" ]] || fail "port $PORT is owned by pid ${LISTENER:-none}, not by launched pid $PID"

HEALTH="$(curl -sf --max-time 5 "$BASE/api/health")" || fail "$BASE/api/health does not answer"
VERSION="$(curl -sf --max-time 5 "$BASE/api/version")" || fail "$BASE/api/version does not answer"
AUTH="$(sed -n 's/^AGNES_VERIFY_AUTH=//p' "$RUN_DIR/env" 2>/dev/null)"
AUTH="${AUTH:-dev}"
if [[ "$AUTH" == real ]]; then
  ANON="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$BASE/api/me/profile")"
  [[ "$ANON" == 401 ]] || fail "$BASE/api/me/profile without a token answered $ANON, expected 401 in real-auth mode"
  [[ -s "$RUN_DIR/state/cli.token" ]] || fail "admin bootstrap has not finished; read $RUN_DIR/state/bootstrap.log"
  ME="$(python3 -c 'import sys; print("Authorization: Bearer " + open(sys.argv[1]).read().strip())' "$RUN_DIR/state/cli.token" \
    | curl -sf --max-time 5 -H @- "$BASE/api/me/profile")" || fail "$BASE/api/me/profile refuses the admin PAT in state/cli.token; delete that file and run bootstrap-admin.sh to mint a new one"
  EXPECTED="admin@verify.localhost"
else
  ME="$(curl -sf --max-time 5 "$BASE/api/me/profile")" || fail "$BASE/api/me/profile does not answer; LOCAL_DEV_MODE is off?"
  EXPECTED="dev@localhost"
fi

PG_PORT="$(sed -n 's/^AGNES_VERIFY_PG_PORT=//p' "$RUN_DIR/env" 2>/dev/null)"
PG_PORT="${PG_PORT:-$((PORT + 46000))}"
source "$SCRIPTS/pg-env.sh"
PG_DATA="$(PGCONNECT_TIMEOUT=5 psql -h 127.0.0.1 -p "$PG_PORT" -U agnes -d agnes -tAc 'SHOW data_directory' 2>/dev/null)"
APP_LISTEN="$(lsof -nP -a -p "$PID" -iTCP -sTCP:LISTEN -Fn 2>/dev/null | sed -n 's/^n//p' | sort -u | tr '\n' ' ')"
PG_LISTEN="$(lsof -nP -iTCP:"$PG_PORT" -sTCP:LISTEN -Fn 2>/dev/null | sed -n 's/^n//p' | sort -u | tr '\n' ' ')"
PYTHON="$ROOT/.venv/bin/python"
[[ -x "$PYTHON" ]] || PYTHON=python3

STOP="$STOP" RELAUNCH="$RELAUNCH" HEALTH="$HEALTH" ME="$ME" VERSION="$VERSION" EXPECTED="$EXPECTED" AUTH="$AUTH" PID="$PID" PORT="$PORT" PG_PORT="$PG_PORT" \
  RUN_DIR="$RUN_DIR" PG_DATA="$PG_DATA" APP_LISTEN="$APP_LISTEN" PG_LISTEN="$PG_LISTEN" OFFLINE_DIR="$SCRIPTS/offline" \
  "$PYTHON" - <<'PY' || exit 1
import json
import os
import re
import sys
from pathlib import Path

env = os.environ
run_dir = Path(env["RUN_DIR"])
pid = int(env["PID"])
port = env["PORT"]
problems: list[str] = []
warnings: list[str] = []


def run_env() -> dict[str, str]:
    values: dict[str, str] = {}
    for line in (run_dir / "env").read_text().splitlines() if (run_dir / "env").exists() else []:
        key, _, value = line.partition("=")
        values[key] = value
    return values


def process_env(target: int) -> dict[str, str] | None:
    proc = Path(f"/proc/{target}/environ")
    if proc.exists():
        try:
            pairs = proc.read_bytes().split(b"\0")
        except OSError:
            return None
        return dict(p.decode("utf-8", "replace").partition("=")[::2] for p in pairs if b"=" in p)
    try:
        import psutil

        return dict(psutil.Process(target).environ())
    except Exception:
        return None


def process_cmdlines() -> list[tuple[int, str]] | None:
    try:
        import psutil

        return [(p.pid, " ".join(p.info["cmdline"] or [])) for p in psutil.process_iter(["cmdline"])]
    except Exception:
        if not Path("/proc").is_dir():
            return None
        found = []
        for entry in Path("/proc").glob("[0-9]*/cmdline"):
            try:
                found.append((int(entry.parent.name), entry.read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")))
            except OSError:
                continue
        return found


def only_loopback(names: str) -> bool:
    entries = names.split()
    return bool(entries) and all(re.match(r"^(127\.0\.0\.1|\[::1\]|localhost):\d+$", e) for e in entries)


h = json.loads(env["HEALTH"])
me = json.loads(env["ME"])
v = json.loads(env["VERSION"])
if h.get("status") != "ok":
    problems.append(f"health status {h.get('status')!r}")
if h.get("db_schema") != "ok" or h.get("current") != h.get("expected"):
    problems.append(f"Postgres schema {h.get('current')} is not at head {h.get('expected')}")
email = (me.get("account") or {}).get("email")
if email != env["EXPECTED"]:
    problems.append(f"signed-in user is {email!r}, expected {env['EXPECTED']}")

settings = run_env()
online = settings.get("AGNES_VERIFY_ONLINE") == "1"
app_env = process_env(pid)

if not only_loopback(env["APP_LISTEN"]):
    problems.append(f"isolation: the app listens on {env['APP_LISTEN'].strip() or 'nothing'}, not only on 127.0.0.1")
if not only_loopback(env["PG_LISTEN"]):
    problems.append(f"isolation: Postgres on {env['PG_PORT']} listens on {env['PG_LISTEN'].strip() or 'nothing'}, not only on 127.0.0.1")
expected_db = f"postgresql+psycopg://agnes@127.0.0.1:{env['PG_PORT']}/agnes"
pg_dir = (run_dir / "state" / "pg").resolve()
if not env["PG_DATA"] or Path(env["PG_DATA"]).resolve() != pg_dir:
    problems.append(f"isolation: Postgres on {env['PG_PORT']} serves {env['PG_DATA'] or 'nothing'}, not this run's {pg_dir}")

if app_env is None:
    problems.append(f"isolation: cannot read the environment of app process {pid} to check it")
else:
    if app_env.get("DATABASE_URL") != expected_db:
        problems.append(f"isolation: the app's DATABASE_URL is not this run's private database {expected_db}")
    for key, label in (("SMTP_HOST", "outbound email"), ("SCHEDULER_API_TOKEN", "scheduled jobs")):
        if app_env.get(key):
            (warnings if online else problems).append(f"isolation: {key} is set, so {label} is on")
    telemetry = sorted(k for k in app_env if k.startswith(("OTEL_EXPORTER", "DD_", "SENTRY_")))
    if telemetry:
        (warnings if online else problems).append(f"isolation: telemetry export variables are set: {', '.join(telemetry)}")
    if not online:
        armed = (run_dir / "offline.armed").read_text().split() if (run_dir / "offline.armed").exists() else []
        guard_dirs = app_env.get("PYTHONPATH", "").split(os.pathsep)
        if env["OFFLINE_DIR"] not in guard_dirs or str(pid) not in armed:
            problems.append(
                "isolation: the outbound guard is not loaded in the app process, so email, webhooks, telemetry "
                f"and connectors could reach the network; stop it with {env['STOP']} and start it "
                f"again with {env['RELAUNCH']}"
            )
        if app_env.get("HTTPS_PROXY") != "http://127.0.0.1:9":
            problems.append("isolation: HTTPS_PROXY is not the dead local proxy, so subprocesses could reach the network")
        allowed = {
            "PATH", "HOME", "USER", "LOGNAME", "SHELL", "TMPDIR", "LANG", "LC_ALL", "LC_CTYPE", "TERM", "TZ",
            "DATA_DIR", "SESSION_DATA_DIR", "STATE_DIR", "CONFIG_DIR", "DATABASE_URL", "AGNES_MCP_INTERNAL_URL",
            "TESTING", "DEBUG", "AGNES_CHAT_ENABLED", "LOCAL_DEV_MODE", "JWT_SECRET_KEY", "PYTHONPATH",
            "AGNES_VERIFY_OFFLINE_LOG", "AGNES_VERIFY_OFFLINE_ARMED", "AGNES_VERIFY_SCENARIO_FILE", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
            "http_proxy", "https_proxy", "all_proxy", "NO_PROXY", "no_proxy", "__CF_USER_TEXT_ENCODING", "SHLVL", "PWD", "_",
        }
        passed = set(settings.get("AGNES_VERIFY_PASSED_ENV", "").split())
        extra = sorted(k for k in app_env if k not in allowed and k not in passed and not re.fullmatch(r"AGNES_[A-Z0-9_]+_ENABLED", k))
        if extra:
            more = f" and {len(extra) - 8} more" if len(extra) > 8 else ""
            problems.append(f"isolation: the app process carries variables the launcher did not set: {', '.join(extra[:8])}{more}")
        if passed:
            warnings.append(f"passed through on request: {', '.join(sorted(passed))}")

cmdlines = process_cmdlines()
if cmdlines is None:
    problems.append("isolation: cannot list processes to look for a scheduler (needs psutil in .venv or /proc)")
for other, cmdline in cmdlines or []:
    if other != pid and re.search(r"services[./]scheduler", cmdline):
        target = (process_env(other) or {}).get("API_URL", "")
        if re.search(rf"(127\.0\.0\.1|localhost):{port}\b", target):
            (warnings if online else problems).append(f"isolation: scheduler process {other} runs jobs against this instance")

refused = (run_dir / "offline.log").read_text().splitlines() if (run_dir / "offline.log").exists() else []
if refused:
    warnings.append(f"{len(refused)} outbound attempt(s) refused, last: {refused[-1].split(' ', 2)[-1]} (see {run_dir / 'offline.log'})")
if online:
    warnings.append("ISOLATION OFF (AGNES_VERIFY_ONLINE=1): this instance may reach the network")

if problems:
    print("doctor: FAIL " + "; ".join(problems))
    sys.exit(1)
isolation = "online, not isolated" if online else "isolated: localhost only, private database, no outbound network, email, webhooks, telemetry or scheduler"
print(f"doctor: OK schema {h['current'][0]}, user {email}, auth {env['AUTH']}, version {v.get('version')}; {isolation}")
for line in warnings:
    print(f"doctor: WARN {line}")
PY
