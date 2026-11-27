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
case "$RESTART" in
  none) RESTART_KIND=none; RESTART_AT=0 ;;
  container:*@*|admin:*@*) RESTART_KIND=${RESTART%%:*}; RESTART_WHAT=${RESTART#*:}; RESTART_WHAT=${RESTART_WHAT%@*}; RESTART_AT=${RESTART##*@} ;;
  *) echo "restart must be none, container:<service>@<seconds> or admin:<target>@<seconds>" >&2; exit 1 ;;
esac
R=$STRESS_RUNS_DIR/$NAME
[ -e "$R" ] && { echo "$R already exists; pick a new run name" >&2; exit 1; }
mkdir -p "$R"
BASE="https://$STRESS_TARGET_HOST"
GEN="cd $REMOTE && ulimit -n 8192 && setsid nohup .venv/bin/python $REMOTE"
STATE_Q=$(printf '%q' "$STRESS_TARGET_STATE_DIR")
APP_Q=$(printf '%q' "$STRESS_TARGET_APP_DIR")
log() { echo "$(date -u +%FT%TZ) $*" | tee -a "$R/timeline.txt"; }
compose() { tg "cd $APP_Q && sudo docker compose $1"; }
api_containers() { compose "ps --format '{{.Name}}'" | grep -E -- '-api[0-9]+-[0-9]+$' | sort -V; }
snapshot() { compose "ps -a --format '{{.Name}} {{.Status}} {{.Image}}'" > "$R/$1"; }
stop_generator() { lg "pkill -f '$STRESS_REMOTE_DIR/[c]oncurrent_load.py' ; true"; }

log "run $NAME rate=$RATE load=$LOAD restart=$RESTART warmup=$WARMUP streams=$STREAMS heavy_rate=$HEAVY_RATE heavy_rows=$HEAVY_ROWS users=$USERS bytes_per_record=$RECORD_BYTES"
lg "pkill -f '$STRESS_REMOTE_DIR/(otlp_ingest|concurrent_load).py' ; true"
APIS=$(api_containers)
[ -n "$APIS" ] || { log "no api replicas found on the target"; exit 1; }
for c in $APIS; do echo "$c $(tg "sudo docker inspect -f '{{.Config.Hostname}}' $c")"; done > "$R/replicas.txt"
CADDY=$(compose "ps --format '{{.Name}}' caddy" | head -1)
PREFIX=$(echo "$CADDY" | sed -E 's/caddy-[0-9]+$//')
snapshot containers-before.txt
tg "sudo docker exec $CADDY wget -qO- http://127.0.0.1:2019/reverse_proxy/upstreams" > "$R/upstreams-before.json"
tg "sudo sh -c 'cd $REMOTE/target && rm -f $STATE_Q/sampler.jsonl $STATE_Q/health.jsonl && setsid nohup python3 container_sampler.py --out $STATE_Q/sampler.jsonl --container-prefix $PREFIX --caddy-container $CADDY --interval $SAMPLE_SECONDS >/dev/null 2>&1 </dev/null & echo \$! > $STATE_Q/sampler.pid'"
tg "sudo env STRESS_TARGET_APP_DIR=$APP_Q STRESS_TARGET_STATE_DIR=$STATE_Q sh -c 'setsid nohup sh $REMOTE/on_target/health_poll.sh $STRESS_TARGET_HOST $STATE_Q/health.jsonl $HEALTH_SECONDS >/dev/null 2>&1 </dev/null & echo \$! > $STATE_Q/health.pid'"

if [ "$STREAMS" != "0" ]; then
  lg_detached "$GEN/concurrent_load.py mcp-streams --base-url $BASE --tokens pats.json --streams $STREAMS --out runs/$NAME-mcp.jsonl >runs/$NAME-mcp.err 2>&1 </dev/null &"
  sleep $(( STREAMS / 10 + 5 ))
  log "streams opened"
fi
DURATION=$(( WARMUP + LOAD ))
T0=$(date -u +%FT%TZ)
lg_detached "$GEN/otlp_ingest.py --base-url $BASE --allow-host $STRESS_TARGET_HOST --i-know-this-is-not-production --tokens telemetry.json --virtual-users $USERS --rate $RATE --duration $DURATION --bytes-per-record $RECORD_BYTES --window-seconds 60 --out runs/$NAME-otlp.jsonl >runs/$NAME-otlp.err 2>&1 </dev/null &"
log "generator started T0=$T0 duration=$DURATION"
if [ "$HEAVY_RATE" != "0" ]; then
  lg_detached "$GEN/concurrent_load.py heavy-queries --base-url $BASE --tokens pats.json --rate $HEAVY_RATE --rows $HEAVY_ROWS --duration $DURATION --out runs/$NAME-heavy.jsonl >runs/$NAME-heavy.err 2>&1 </dev/null &"
  log "heavy queries started"
fi
START=$(date +%s)
since_start() { echo $(( $(date +%s) - START )); }
if [ "$RESTART_KIND" != "none" ]; then
  WAIT=$(( WARMUP + RESTART_AT - $(since_start) - STRESS_DETACH_SECONDS ))
  [ "$WAIT" -gt 0 ] && sleep "$WAIT"
  log "restart $RESTART"
  if [ "$RESTART_KIND" = "container" ]; then
    compose "restart $RESTART_WHAT" >> "$R/timeline.txt" 2>&1
  else
    target_sudo admin_api.sh "$STRESS_TARGET_HOST" POST /api/admin/processes/restart "{\"target\":\"$RESTART_WHAT\"}" >> "$R/timeline.txt"
    echo >> "$R/timeline.txt"
  fi
  log "restart_requested"
fi
REMAINING=$(( DURATION + STRESS_DETACH_SECONDS - $(since_start) ))
while [ "$REMAINING" -gt 0 ]; do
  sleep $(( REMAINING < 120 ? REMAINING : 120 ))
  echo "$(date -u +%FT%TZ) $(compose "ps --format '{{.Name}} {{.Status}}'" | grep -E -- '-api[0-9]+-' | sort -V | tr '\n' ';')" >> "$R/replica-status.txt"
  REMAINING=$(( DURATION + STRESS_DETACH_SECONDS - $(since_start) ))
done
log "load window over"
stop_generator
sleep "$SETTLE"
tg "sudo sh -c 'kill \$(cat $STATE_Q/sampler.pid) \$(cat $STATE_Q/health.pid) 2>/dev/null; rm -f $STATE_Q/sampler.pid $STATE_Q/health.pid'"
target_sudo ledger_dump.sh "$T0" > "$R/ledger.csv"
target_sudo admin_api.sh "$STRESS_TARGET_HOST" GET "/api/admin/telemetry/health?window=1h" > "$R/health-1h.json"
[ "$RESTART_KIND" = "admin" ] && target_sudo admin_api.sh "$STRESS_TARGET_HOST" GET "/api/admin/processes/restarts?limit=5" > "$R/restarts.json"
tg "sudo docker logs --since $T0 $CADDY 2>&1 | python3 $REMOTE/on_target/caddy_log.py" > "$R/caddy-non200.txt"
tg "sudo docker logs --since $T0 $CADDY 2>&1 | python3 $REMOTE/on_target/caddy_log.py --summary" > "$R/caddy-summary.txt"
for c in $APIS; do tg "sudo docker logs --since $T0 $c 2>&1 | grep -F 'process restart'" | sed "s/^/$c /"; done > "$R/restart-log.txt"
tg "sudo cat $STATE_Q/sampler.jsonl" > "$R/sampler.jsonl"
tg "sudo cat $STATE_Q/health.jsonl" > "$R/health.jsonl"
snapshot containers-after.txt
echo "oom_kills_in_dmesg $(tg "sudo dmesg 2>/dev/null | grep -ic 'killed process'")" >> "$R/containers-after.txt"
for f in otlp.jsonl otlp.err mcp.jsonl mcp.err heavy.jsonl heavy.err; do
  lg "cat $REMOTE/runs/$NAME-$f 2>/dev/null" > "$R/$f"
done
python3 "$STRESS_TOOLS_DIR/analyze_run.py" "$R" > "$R/analysis.json"
log "done; ledger rows $(( $(wc -l < "$R/ledger.csv") - 1 )); caddy non-2xx lines $(wc -l < "$R/caddy-non200.txt"); analysis in $R/analysis.json"
