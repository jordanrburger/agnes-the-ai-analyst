#!/bin/bash
set -uo pipefail
source "$(dirname "$0")/env.sh"
NAME=${1:?usage: run.sh <name> <otlp-requests-per-minute> <load-seconds> [none | container:<service>@<seconds> | admin:<target>@<seconds>]}
RATE=${2:?OTLP requests per minute}
LOAD=${3:?load seconds after the warm-up}
RESTART=${4:-none}
WARMUP=${STRESS_WARMUP_SECONDS:-120}
STREAMS=${STRESS_STREAMS:-600}
HEAVY_RATE=${STRESS_HEAVY_RATE:-330}
HEAVY_ROWS=${STRESS_HEAVY_ROWS:-100000000}
USERS=${STRESS_VIRTUAL_USERS:-250}
RECORD_BYTES=${STRESS_BYTES_PER_RECORD:-4000}
SAMPLE_SECONDS=${STRESS_SAMPLER_SECONDS:-10}
HEALTH_SECONDS=${STRESS_HEALTH_SECONDS:-60}
SETTLE=${STRESS_SETTLE_SECONDS:-90}
STREAM_WAIT=${STRESS_STREAM_WAIT_SECONDS:-180}
SAFETY_PAUSE=5
WINDOW=60
fail() { echo "$*" >&2; exit 1; }
[[ "$NAME" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || fail "run name must start with a letter or digit and hold only letters, digits, dot, dash or underscore"
for n in "$STRESS_DETACH_SECONDS" "$RATE" "$LOAD" "$WARMUP" "$STREAMS" "$HEAVY_RATE" "$HEAVY_ROWS" "$USERS" "$RECORD_BYTES" "$SAMPLE_SECONDS" "$HEALTH_SECONDS" "$SETTLE" "$STREAM_WAIT"; do
  [[ "$n" =~ ^(0|[1-9][0-9]*)$ ]] || fail "numeric parameters must be whole numbers without leading zeros, got $n"
done
(( SAMPLE_SECONDS > 0 && SAMPLE_SECONDS <= 30 )) || fail "STRESS_SAMPLER_SECONDS must be between 1 and 30 so the analysis sees every minute"
(( LOAD >= 300 )) || fail "the load must last at least 300 s"
DURATION=$(( WARMUP + LOAD ))
(( DURATION > 0 && DURATION % WINDOW == 0 )) || fail "warm-up plus load ($DURATION s) must be a positive multiple of $WINDOW s"
case "$RESTART" in
  none) RESTART_KIND=none; RESTART_WHAT=""; RESTART_AT=0 ;;
  container:*@*|admin:*@*) RESTART_KIND=${RESTART%%:*}; RESTART_WHAT=${RESTART#*:}; RESTART_WHAT=${RESTART_WHAT%@*}; RESTART_AT=${RESTART##*@} ;;
  *) fail "restart must be none, container:<service>@<seconds> or admin:<target>@<seconds>" ;;
esac
if [ "$RESTART_KIND" != none ]; then
  [[ "$RESTART_WHAT" =~ ^[A-Za-z0-9][A-Za-z0-9_-]*$ ]] || fail "the restart needs a service or target name"
  (( LOAD >= 480 )) || fail "a run with a restart needs a load of at least 480 s"
  if ! [[ "$RESTART_AT" =~ ^(0|[1-9][0-9]*)$ ]] || (( RESTART_AT < 240 || RESTART_AT > LOAD - 240 )); then
    fail "the restart must come at least 240 s after the warm-up and 240 s before the end of the load"
  fi
fi
R=$STRESS_RUNS_DIR/$NAME
[ -e "$R" ] && fail "$R already exists; pick a new run name"
BASE="https://$STRESS_TARGET_HOST"
T_DIR=$(target_home)/$STRESS_REMOTE_DIR
G_RUN="runs/$NAME"
T_RUN="$STATE_DIR/runs/$NAME"
LOCK="$REMOTE/campaign.lock"
OWNER="$NAME-$$-$(date +%s)"
MINE_OUT="[r]uns/${NAME//./\\.}/"
ESC_DIR=${STRESS_REMOTE_DIR//./\\.}
MINE="/$ESC_DIR/.*$MINE_OUT"
log() { echo "$(date -u +%FT%TZ) $*" | tee -a "$R/timeline.txt"; }
compose() { tg "cd $STRESS_TARGET_APP_DIR && sudo docker compose $1"; }
snapshot() { compose "ps -a --format '{{.Name}} {{.Status}} {{.Image}}'" > "$R/$1"; }
stop_side_load() { lg "pkill -f -- '/$ESC_DIR/[c]oncurrent_load\.py .*$MINE_OUT' ; true"; }
stop_monitors() { tg "sudo sh -c 'failed=0; for p in $T_RUN/sampler.pid $T_RUN/health.pid $T_RUN/caddy.pid; do [ -f \$p ] || continue; pid=\$(cat \$p); case \"\$pid\" in \"\"|*[!0-9]*) failed=1; continue ;; esac; kill \$pid 2>/dev/null; i=0; while kill -0 \$pid 2>/dev/null && [ \$i -lt 60 ]; do sleep 1; i=\$((i+1)); done; if kill -0 \$pid 2>/dev/null; then failed=1; else rm -f \$p; fi; done; exit \$failed'"; }
release_lock() {
  lg "if [ ! -e $LOCK ]; then exit 0; elif [ \"\$(cat $LOCK/owner 2>/dev/null)\" = $OWNER ]; then rm -rf $LOCK; else exit 1; fi" \
    || { echo "could not release $LOCK on the generator; remove it by hand once no run is active" >&2; return 1; }
}
RESERVED=0
generator_idle() { lg "pgrep -f -- '$MINE' >/dev/null; [ \$? -eq 1 ]"; }
abort() {
  log "aborted: $*"
  if [ "$RESERVED" = 1 ]; then
    for _ in 1 2 3 4 5 6; do lg "pkill -f -- '$MINE' ; true"; generator_idle && break; sleep 5; done
    stop_monitors || { log "the target monitors may still run; $LOCK stays held, stop them and remove it by hand"; exit 1; }
    generator_idle || { log "this run's generator processes did not stop; $LOCK stays held, stop them and remove it by hand"; exit 1; }
  fi
  release_lock
  exit 1
}
refuse() {
  echo "$*" >&2
  release_lock
  exit 1
}

if ! lg "mkdir -p $REMOTE/runs && mkdir $LOCK && { echo $OWNER > $LOCK/owner || { rm -rf $LOCK; exit 1; }; }"; then
  fail "another campaign holds $LOCK on the generator; one campaign per host pair"
fi
trap 'abort interrupted' INT TERM
lg "mkdir $REMOTE/$G_RUN" || refuse "$G_RUN already exists on the generator; pick a new run name"
tg "sudo mkdir -p $STATE_DIR/runs && sudo mkdir $T_RUN" || refuse "$T_RUN already exists on the target; pick a new run name"
RESERVED=1
mkdir -p "$R"
if [ "$RESTART_KIND" = container ]; then
  compose "--profile tls config --services" | grep -qx "$RESTART_WHAT" || abort "no compose service $RESTART_WHAT on the target"
fi
API_SERVICES=$(compose "--profile tls config --services" | grep -E '^api[0-9]+$' | sort -V)
REPLICAS=$(echo "$API_SERVICES" | grep -c .)
[ "$REPLICAS" -gt 0 ] || abort "the campaign compose set defines no api replicas"
APIS=""
for svc in $API_SERVICES; do
  c=$(compose "ps --status running --format '{{.Name}}' $svc" | head -1)
  [ -n "$c" ] || abort "api replica $svc is not running"
  APIS="$APIS $c"
done
log "run $NAME rate=$RATE load=$LOAD restart=$RESTART replicas=$REPLICAS warmup=$WARMUP streams=$STREAMS heavy_rate=$HEAVY_RATE heavy_rows=$HEAVY_ROWS users=$USERS bytes_per_record=$RECORD_BYTES sampler_seconds=$SAMPLE_SECONDS health_seconds=$HEALTH_SECONDS settle_seconds=$SETTLE stream_wait_seconds=$STREAM_WAIT detach_seconds=$STRESS_DETACH_SECONDS"
for c in $APIS; do
  h=$(tg "sudo docker inspect -f '{{.Config.Hostname}}' $c")
  [ -n "$h" ] || abort "could not read the host name of $c"
  echo "$c $h"
done > "$R/replicas.txt"
CADDY=$(compose "ps --format '{{.Name}}' caddy" | head -1)
[ -n "$CADDY" ] || abort "no caddy container on the target"
PREFIX=${CADDY%caddy-*}
snapshot containers-before.txt
tg "sudo docker exec $CADDY wget -qO- http://127.0.0.1:2019/reverse_proxy/upstreams" > "$R/upstreams-before.json"
tg "sudo sh -c 'setsid nohup docker logs -f --since 1s $CADDY > $T_RUN/caddy.log 2>&1 </dev/null & echo \$! > $T_RUN/caddy.pid'"
tg "sudo sh -c 'cd $T_DIR/on_target || exit 1; setsid nohup python3 container_sampler.py --out $T_RUN/sampler.jsonl --container-prefix $PREFIX --caddy-container $CADDY --interval $SAMPLE_SECONDS >/dev/null 2>&1 </dev/null & echo \$! > $T_RUN/sampler.pid'"
tg "sudo env STRESS_TARGET_APP_DIR=$STRESS_TARGET_APP_DIR STRESS_TARGET_STATE_DIR=$STATE_DIR sh -c 'setsid nohup sh $T_DIR/on_target/health_poll.sh $STRESS_TARGET_HOST $T_RUN/health.jsonl $HEALTH_SECONDS >/dev/null 2>&1 </dev/null & echo \$! > $T_RUN/health.pid'"
sleep $(( SAMPLE_SECONDS + 5 ))
tg "sudo test -s $T_RUN/sampler.jsonl" || abort "the container sampler wrote nothing"
tg "sudo sh -c 'kill -0 \$(cat $T_RUN/caddy.pid)'" || abort "the Caddy log follower is not running"
tg "sudo cat $T_RUN/health.jsonl" | python3 -c '
import json, sys
rows = [json.loads(line) for line in sys.stdin if line.strip()]
sys.exit(0 if any(isinstance(r.get("freshness"), dict) and isinstance(r.get("inbox"), dict) for r in rows) else 1)' \
  || abort "the health poller got no valid health and inbox answer"

if [ "$STREAMS" != "0" ]; then
  lg_detached "cd $REMOTE && ulimit -n 8192 && setsid nohup .venv/bin/python $REMOTE/concurrent_load.py mcp-streams --base-url $BASE --tokens pats.json --streams $STREAMS --out $G_RUN/mcp.jsonl >$G_RUN/mcp.err 2>&1 </dev/null &"
  OPEN=0
  for _ in $(seq 1 $(( STREAM_WAIT / 10 ))); do
    OPEN=$(lg "grep '\"ev\": \"tick\"' $REMOTE/$G_RUN/mcp.jsonl 2>/dev/null | tail -1" | python3 -c '
import json, sys, time
line = sys.stdin.read().strip()
tick = json.loads(line) if line else {}
print(tick.get("open_ok", 0) if time.time() - tick.get("t", 0) < 60 else 0)')
    [ "$OPEN" -ge "$STREAMS" ] && break
    sleep 10
  done
  [ "$OPEN" -ge "$STREAMS" ] || abort "only $OPEN of $STREAMS MCP streams open after $STREAM_WAIT s"
  log "streams open=$OPEN"
fi
T0=$(date -u +%FT%TZ)
START=$(date +%s)
lg_detached "cd $REMOTE && ulimit -n 8192 && setsid nohup sh -c '.venv/bin/python $REMOTE/otlp_ingest.py --base-url $BASE --allow-host $TARGET_HOSTNAME --i-know-this-is-not-production --tokens telemetry.json --virtual-users $USERS --rate $RATE --duration $DURATION --bytes-per-record $RECORD_BYTES --window-seconds $WINDOW --out $G_RUN/otlp.jsonl; echo \$? > $G_RUN/otlp.exit' >$G_RUN/otlp.err 2>&1 </dev/null &"
log "generator started T0=$T0 duration=$DURATION"
if [ "$HEAVY_RATE" != "0" ]; then
  lg_detached "cd $REMOTE && ulimit -n 8192 && setsid nohup .venv/bin/python $REMOTE/concurrent_load.py heavy-queries --base-url $BASE --tokens pats.json --rate $HEAVY_RATE --rows $HEAVY_ROWS --duration $DURATION --out $G_RUN/heavy.jsonl >$G_RUN/heavy.err 2>&1 </dev/null &"
  log "heavy queries started"
fi
since_start() { echo $(( $(date +%s) - START )); }
if [ "$RESTART_KIND" != "none" ]; then
  WAIT=$(( SAFETY_PAUSE + WARMUP + RESTART_AT - $(since_start) ))
  (( WAIT >= -30 )) || abort "the launches took $(( -WAIT )) s past the restart deadline; lower STRESS_DETACH_SECONDS or restart later"
  if [ "$WAIT" -gt 0 ]; then sleep "$WAIT"; else log "restart deadline missed by $(( -WAIT )) s"; fi
  log "restart $RESTART"
  if [ "$RESTART_KIND" = "container" ]; then
    compose "restart $RESTART_WHAT" >> "$R/timeline.txt" 2>&1 || abort "docker compose restart $RESTART_WHAT failed"
  else
    target_sudo admin_api.sh "$STRESS_TARGET_HOST" POST /api/admin/processes/restart "{\"target\":\"$RESTART_WHAT\"}" > "$R/restart-response.json" \
      || abort "the restart request was refused: $(cat "$R/restart-response.json")"
    python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print((d.get("request") or d)["id"])' "$R/restart-response.json" > "$R/restart-request.txt" \
      || abort "the restart answer carries no request id"
  fi
  log "restart_requested"
fi
REMAINING=$(( SAFETY_PAUSE + DURATION + 30 - $(since_start) ))
while [ "$REMAINING" -gt 0 ]; do
  sleep $(( REMAINING < 120 ? REMAINING : 120 ))
  echo "$(date -u +%FT%TZ) $(compose "ps --format '{{.Name}} {{.Status}}'" | grep -E -- '-api[0-9]+-' | sort -V | tr '\n' ';')" >> "$R/replica-status.txt"
  REMAINING=$(( SAFETY_PAUSE + DURATION + 30 - $(since_start) ))
done
log "load window over"
stop_side_load
side_load_idle() { lg "pgrep -f -- '/$ESC_DIR/[c]oncurrent_load\.py .*$MINE_OUT' >/dev/null; [ \$? -eq 1 ]"; }
for _ in $(seq 1 12); do side_load_idle && break; sleep 5; stop_side_load; done
side_load_idle || abort "the side load did not stop"
GEN_DONE=0
for _ in $(seq 1 30); do lg "test -f $REMOTE/$G_RUN/otlp.exit" && { GEN_DONE=1; break; }; sleep 10; done
[ "$GEN_DONE" = 1 ] || abort "otlp_ingest.py did not finish within 300 s of its end"
sleep "$SETTLE"
MONITORS_STOPPED=1
tg "sudo sh -c 'kill -0 \$(cat $T_RUN/caddy.pid)'" || { log "the Caddy log follower died during the run"; CADDY_DIED=1; }
tg "sudo sh -c 'kill -0 \$(cat $T_RUN/health.pid)'" || echo health_poller_died >> "$R/collection-errors.txt"
tg "sudo sh -c 'kill -0 \$(cat $T_RUN/sampler.pid)'" || echo sampler_died >> "$R/collection-errors.txt"
stop_monitors || { MONITORS_STOPPED=0; log "the target monitors could not be confirmed stopped"; }
collect_error() { echo "$1" >> "$R/collection-errors.txt"; log "could not collect $1"; }
target_sudo ledger_dump.sh "$T0" > "$R/ledger.csv" || collect_error ledger
target_sudo admin_api.sh "$STRESS_TARGET_HOST" GET "/api/admin/telemetry/health?window=1h" > "$R/health-1h.json" \
  && python3 -c 'import json,sys; sys.exit(0 if isinstance(json.load(open(sys.argv[1])).get("freshness"), dict) else 1)' "$R/health-1h.json" 2>/dev/null \
  || collect_error health-1h
if [ "$RESTART_KIND" = "admin" ]; then
  target_sudo admin_api.sh "$STRESS_TARGET_HOST" GET "/api/admin/processes/restarts?limit=20" > "$R/restarts.json" || collect_error restarts
fi
if [ -z "${CADDY_DIED:-}" ] && tg "sudo test -s $T_RUN/caddy.log"; then
  tg "sudo sh -c 'python3 $T_DIR/on_target/caddy_log.py < $T_RUN/caddy.log'" > "$R/caddy-non200.txt" || collect_error caddy-detail
  tg "sudo sh -c 'python3 $T_DIR/on_target/caddy_log.py --summary < $T_RUN/caddy.log'" > "$R/caddy-summary.txt" || { rm -f "$R/caddy-summary.txt"; collect_error caddy; }
else
  log "no complete Caddy log; the run has no Caddy record"
fi
for c in $APIS; do tg "sudo docker logs --since $T0 $c 2>&1 | grep -F 'process restart'" | sed "s/^/$c /"; done > "$R/restart-log.txt"
tg "sudo cat $T_RUN/sampler.jsonl" > "$R/sampler.jsonl" || collect_error sampler
tg "sudo cat $T_RUN/health.jsonl" > "$R/health.jsonl" || collect_error health
snapshot containers-after.txt
if OOMS=$(tg "sudo sh -c 'dmesg > $T_RUN/dmesg.txt 2>/dev/null || exit 9; grep -ic \"killed process\" $T_RUN/dmesg.txt; exit 0'") && [[ "$OOMS" =~ ^[0-9]+$ ]]; then
  echo "oom_kill_lines_in_retained_dmesg $OOMS" >> "$R/containers-after.txt"
else
  echo "oom_kills_in_dmesg unavailable" >> "$R/containers-after.txt"
fi
for f in otlp.jsonl otlp.err otlp.exit mcp.jsonl mcp.err heavy.jsonl heavy.err; do
  lg "if [ -e $REMOTE/$G_RUN/$f ]; then cat $REMOTE/$G_RUN/$f; fi" > "$R/$f" || collect_error "$f"
done
trap - INT TERM
LOCK_OK=0
if [ "$MONITORS_STOPPED" = 1 ]; then
  release_lock || LOCK_OK=1
else
  log "$LOCK stays held until the target monitors are stopped by hand"
  LOCK_OK=1
fi
python3 "$STRESS_TOOLS_DIR/analyze_run.py" "$R" > "$R/analysis.json"
ANALYSIS=$?
GEN_EXIT=$(cat "$R/otlp.exit" 2>/dev/null)
log "done; otlp_ingest exit ${GEN_EXIT:-missing}; ledger rows $(( $(wc -l < "$R/ledger.csv") - 1 )); caddy non-2xx lines $(wc -l < "$R/caddy-non200.txt" 2>/dev/null || echo 0); analysis complete=$([ "$ANALYSIS" = 0 ] && echo yes || echo no)"
[[ "${GEN_EXIT:-}" =~ ^[1-9][0-9]*$ ]] && exit "$GEN_EXIT"
[ "$ANALYSIS" = 0 ] || exit 1
[ "${GEN_EXIT:-}" = 0 ] || exit 1
exit "$LOCK_OK"
