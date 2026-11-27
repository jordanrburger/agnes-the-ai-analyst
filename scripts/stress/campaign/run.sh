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
[[ "$NAME" =~ ^[A-Za-z0-9._-]+$ ]] || fail "run name must be letters, digits, dot, dash or underscore"
for n in "$RATE" "$LOAD" "$WARMUP" "$STREAMS" "$HEAVY_RATE" "$HEAVY_ROWS" "$USERS" "$RECORD_BYTES" "$SAMPLE_SECONDS" "$HEALTH_SECONDS" "$SETTLE" "$STREAM_WAIT"; do
  [[ "$n" =~ ^[0-9]+$ ]] || fail "numeric parameters must be whole numbers, got $n"
done
DURATION=$(( WARMUP + LOAD ))
(( DURATION % WINDOW == 0 )) || fail "warm-up plus load ($DURATION s) must be a multiple of $WINDOW s"
case "$RESTART" in
  none) RESTART_KIND=none; RESTART_WHAT=""; RESTART_AT=0 ;;
  container:*@*|admin:*@*) RESTART_KIND=${RESTART%%:*}; RESTART_WHAT=${RESTART#*:}; RESTART_WHAT=${RESTART_WHAT%@*}; RESTART_AT=${RESTART##*@} ;;
  *) fail "restart must be none, container:<service>@<seconds> or admin:<target>@<seconds>" ;;
esac
[[ "$RESTART_WHAT" =~ ^[A-Za-z0-9_-]*$ && "$RESTART_AT" =~ ^[0-9]+$ ]] || fail "restart service or target and seconds must be plain"
(( RESTART_AT < LOAD )) || [ "$RESTART_KIND" = none ] || fail "the restart must fall inside the load window"
R=$STRESS_RUNS_DIR/$NAME
[ -e "$R" ] && fail "$R already exists; pick a new run name"
mkdir -p "$R"
BASE="https://$STRESS_TARGET_HOST"
T_DIR=$(target_home)/$STRESS_REMOTE_DIR
GEN="cd $REMOTE && ulimit -n 8192 && setsid nohup .venv/bin/python $REMOTE"
LOCK="$REMOTE/campaign.lock"
log() { echo "$(date -u +%FT%TZ) $*" | tee -a "$R/timeline.txt"; }
compose() { tg "cd $STRESS_TARGET_APP_DIR && sudo docker compose $1"; }
snapshot() { compose "ps -a --format '{{.Name}} {{.Status}} {{.Image}}'" > "$R/$1"; }
stop_side_load() { lg "pkill -f '$STRESS_REMOTE_DIR/[c]oncurrent_load.py' ; true"; }
stop_monitors() { tg "sudo sh -c 'for p in $STATE_DIR/sampler-$NAME.pid $STATE_DIR/health-$NAME.pid; do [ -f \$p ] && kill \$(cat \$p) 2>/dev/null; rm -f \$p; done'"; }
abort() {
  log "aborted: $*"
  lg "pkill -f '$STRESS_REMOTE_DIR/[o]tlp_ingest.py' ; true"
  stop_side_load
  stop_monitors
  lg "rmdir $LOCK" >/dev/null 2>&1
  exit 1
}
trap 'abort interrupted' INT TERM

lg "mkdir -p $REMOTE/runs && mkdir $LOCK" || fail "another campaign holds $LOCK on the generator; one campaign per host pair"
log "run $NAME rate=$RATE load=$LOAD restart=$RESTART warmup=$WARMUP streams=$STREAMS heavy_rate=$HEAVY_RATE heavy_rows=$HEAVY_ROWS users=$USERS bytes_per_record=$RECORD_BYTES"
APIS=$(compose "ps --format '{{.Name}}'" | grep -E -- '-api[0-9]+-[0-9]+$' | sort -V)
[ -n "$APIS" ] || abort "no api replicas found on the target"
for c in $APIS; do echo "$c $(tg "sudo docker inspect -f '{{.Config.Hostname}}' $c")"; done > "$R/replicas.txt"
CADDY=$(compose "ps --format '{{.Name}}' caddy" | head -1)
[ -n "$CADDY" ] || abort "no caddy container on the target"
PREFIX=${CADDY%caddy-*}
snapshot containers-before.txt
tg "sudo docker exec $CADDY wget -qO- http://127.0.0.1:2019/reverse_proxy/upstreams" > "$R/upstreams-before.json"
tg "sudo sh -c 'cd $T_DIR/on_target && setsid nohup python3 container_sampler.py --out $STATE_DIR/sampler-$NAME.jsonl --container-prefix $PREFIX --caddy-container $CADDY --interval $SAMPLE_SECONDS >/dev/null 2>&1 </dev/null & echo \$! > $STATE_DIR/sampler-$NAME.pid'"
tg "sudo env STRESS_TARGET_APP_DIR=$STRESS_TARGET_APP_DIR STRESS_TARGET_STATE_DIR=$STATE_DIR sh -c 'setsid nohup sh $T_DIR/on_target/health_poll.sh $STRESS_TARGET_HOST $STATE_DIR/health-$NAME.jsonl $HEALTH_SECONDS >/dev/null 2>&1 </dev/null & echo \$! > $STATE_DIR/health-$NAME.pid'"
sleep $(( SAMPLE_SECONDS + 5 ))
tg "sudo test -s $STATE_DIR/sampler-$NAME.jsonl && sudo test -s $STATE_DIR/health-$NAME.jsonl" || abort "a target monitor wrote nothing"

if [ "$STREAMS" != "0" ]; then
  lg_detached "$GEN/concurrent_load.py mcp-streams --base-url $BASE --tokens pats.json --streams $STREAMS --out runs/$NAME-mcp.jsonl >runs/$NAME-mcp.err 2>&1 </dev/null &"
  OPEN=0
  for _ in $(seq 1 $(( STREAM_WAIT / 10 ))); do
    OPEN=$(lg "grep '\"ev\": \"tick\"' $REMOTE/runs/$NAME-mcp.jsonl 2>/dev/null | tail -1" | python3 -c 'import json,sys; t=sys.stdin.read().strip(); print(json.loads(t)["open_ok"] if t else 0)')
    [ "$OPEN" -ge "$STREAMS" ] && break
    sleep 10
  done
  [ "$OPEN" -ge "$STREAMS" ] || abort "only $OPEN of $STREAMS MCP streams open after $STREAM_WAIT s"
  log "streams open=$OPEN"
fi
T0=$(date -u +%FT%TZ)
START=$(date +%s)
lg_detached "cd $REMOTE && ulimit -n 8192 && setsid nohup sh -c '.venv/bin/python $REMOTE/otlp_ingest.py --base-url $BASE --allow-host $STRESS_TARGET_HOST --i-know-this-is-not-production --tokens telemetry.json --virtual-users $USERS --rate $RATE --duration $DURATION --bytes-per-record $RECORD_BYTES --window-seconds $WINDOW --out runs/$NAME-otlp.jsonl; echo \$? > runs/$NAME-otlp.exit' >runs/$NAME-otlp.err 2>&1 </dev/null &"
log "generator started T0=$T0 duration=$DURATION"
if [ "$HEAVY_RATE" != "0" ]; then
  lg_detached "$GEN/concurrent_load.py heavy-queries --base-url $BASE --tokens pats.json --rate $HEAVY_RATE --rows $HEAVY_ROWS --duration $DURATION --out runs/$NAME-heavy.jsonl >runs/$NAME-heavy.err 2>&1 </dev/null &"
  log "heavy queries started"
fi
since_start() { echo $(( $(date +%s) - START )); }
if [ "$RESTART_KIND" != "none" ]; then
  WAIT=$(( SAFETY_PAUSE + WARMUP + RESTART_AT - $(since_start) ))
  [ "$WAIT" -gt 0 ] && sleep "$WAIT"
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
for _ in $(seq 1 30); do lg "test -f $REMOTE/runs/$NAME-otlp.exit" && break; sleep 10; done
sleep "$SETTLE"
stop_monitors
trap - INT TERM
lg "rmdir $LOCK"
target_sudo ledger_dump.sh "$T0" > "$R/ledger.csv"
target_sudo admin_api.sh "$STRESS_TARGET_HOST" GET "/api/admin/telemetry/health?window=1h" > "$R/health-1h.json"
[ "$RESTART_KIND" = "admin" ] && target_sudo admin_api.sh "$STRESS_TARGET_HOST" GET "/api/admin/processes/restarts?limit=20" > "$R/restarts.json"
tg "sudo docker logs --since $T0 $CADDY 2>&1 | python3 $T_DIR/on_target/caddy_log.py" > "$R/caddy-non200.txt"
tg "sudo docker logs --since $T0 $CADDY 2>&1 | python3 $T_DIR/on_target/caddy_log.py --summary" > "$R/caddy-summary.txt"
for c in $APIS; do tg "sudo docker logs --since $T0 $c 2>&1 | grep -F 'process restart'" | sed "s/^/$c /"; done > "$R/restart-log.txt"
tg "sudo cat $STATE_DIR/sampler-$NAME.jsonl" > "$R/sampler.jsonl"
tg "sudo cat $STATE_DIR/health-$NAME.jsonl" > "$R/health.jsonl"
snapshot containers-after.txt
echo "oom_kills_in_dmesg $(tg "sudo dmesg 2>/dev/null | grep -ic 'killed process'")" >> "$R/containers-after.txt"
for f in otlp.jsonl otlp.err otlp.exit mcp.jsonl mcp.err heavy.jsonl heavy.err; do
  lg "cat $REMOTE/runs/$NAME-$f 2>/dev/null" > "$R/$f"
done
python3 "$STRESS_TOOLS_DIR/analyze_run.py" "$R" > "$R/analysis.json"
ANALYSIS=$?
GEN_EXIT=$(cat "$R/otlp.exit" 2>/dev/null)
log "done; otlp_ingest exit ${GEN_EXIT:-missing}; ledger rows $(( $(wc -l < "$R/ledger.csv") - 1 )); caddy non-2xx lines $(wc -l < "$R/caddy-non200.txt"); analysis complete=$([ "$ANALYSIS" = 0 ] && echo yes || echo no)"
[ "$ANALYSIS" = 0 ] || exit 1
[ "${GEN_EXIT:-}" = 0 ] || exit "${GEN_EXIT:-1}"
