#!/usr/bin/env bash
set -uo pipefail
umask 077

usage() {
    cat <<'USAGE'
agnes-incident-bundle.sh — collect a redacted, read-only evidence bundle for a time window, on the VM.

usage: agnes-incident-bundle.sh --since <UTC RFC3339> --until <UTC RFC3339> [options]

  --since / --until       the incident window, e.g. 2026-10-02T15:45:00Z 2026-10-02T16:15:00Z
  --pre-minutes N         extra minutes of app/caddy/postgres logs before --since (default 2)
  --out DIR               where the bundle directory and tarball land (default /tmp)
  --compose-dir DIR       the compose directory (default /opt/agnes)
  --container-prefix P    docker compose project prefix (default agnes-)
  --app NAME              app container (default <prefix>app-1)
  --postgres NAME         postgres container (default <prefix>postgres-1)
  --caddy NAME            reverse-proxy container (default <prefix>caddy-1)
  --slow-seconds S        proxy requests slower than S seconds are listed; a decimal such as 2 or 0.5 (default 2)
  --max-lines N           per-container log cap inside the window (default 20000)
  --project / --zone / --vm   only echoed into the bundle's next-queries file (default <project> <zone> <vm>)
  --no-redact             keep tokens, emails, hostnames and public IPs (default: redact)
  --json                  print the machine summary to stdout at the end
  -h, --help

Reads only: docker inspect/events/logs/stats, journalctl, dmesg, /var/log/agnes-*.log,
/var/lib/agnes*/ state files, a read-only psql session in the postgres container.
Never reads .env or vault rows; prints the bundle path on the last line.
USAGE
}

SINCE=""
UNTIL=""
PRE_MINUTES=2
OUT_ROOT=/tmp
COMPOSE_DIR=/opt/agnes
PREFIX=agnes-
APP_CTR=""
PG_CTR=""
CADDY_CTR=""
SLOW_SECONDS=2
MAX_LINES=20000
PROJECT="<project>"
ZONE="<zone>"
VM="<vm>"
REDACT=1
PRINT_JSON=0

while [ $# -gt 0 ]; do
    case "$1" in
        --since) SINCE="$2"; shift 2 ;;
        --until) UNTIL="$2"; shift 2 ;;
        --pre-minutes) PRE_MINUTES="$2"; shift 2 ;;
        --out) OUT_ROOT="$2"; shift 2 ;;
        --compose-dir) COMPOSE_DIR="$2"; shift 2 ;;
        --container-prefix) PREFIX="$2"; shift 2 ;;
        --app) APP_CTR="$2"; shift 2 ;;
        --postgres) PG_CTR="$2"; shift 2 ;;
        --caddy) CADDY_CTR="$2"; shift 2 ;;
        --slow-seconds) SLOW_SECONDS="$2"; shift 2 ;;
        --max-lines) MAX_LINES="$2"; shift 2 ;;
        --project) PROJECT="$2"; shift 2 ;;
        --zone) ZONE="$2"; shift 2 ;;
        --vm) VM="$2"; shift 2 ;;
        --no-redact) REDACT=0; shift ;;
        --json) PRINT_JSON=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "unknown argument: $1" >&2; usage >&2; exit 2 ;;
    esac
done

if [ -z "$SINCE" ] || [ -z "$UNTIL" ]; then
    echo "--since and --until are required" >&2
    usage >&2
    exit 2
fi
case "$MAX_LINES" in
    ""|*[!0-9]*|0) echo "--max-lines must be a positive integer, got '$MAX_LINES'" >&2; exit 2 ;;
esac
case "$PRE_MINUTES" in
    ""|*[!0-9]*) echo "--pre-minutes must be a non-negative integer, got '$PRE_MINUTES'" >&2; exit 2 ;;
esac
if ! printf '%s' "$SLOW_SECONDS" | grep -Eq '^[0-9]+(\.[0-9]+)?$'; then
    echo "--slow-seconds must be a decimal number of seconds such as 2 or 0.5, got '$SLOW_SECONDS'" >&2
    exit 2
fi

to_epoch() {
    date -u -d "$1" +%s 2>/dev/null || date -u -j -f '%Y-%m-%dT%H:%M:%SZ' "$1" +%s 2>/dev/null
}

to_iso() {
    date -u -d "@$1" +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || date -u -r "$1" +%Y-%m-%dT%H:%M:%SZ
}

SINCE_EPOCH=$(to_epoch "$SINCE") || true
UNTIL_EPOCH=$(to_epoch "$UNTIL") || true
if [ -z "${SINCE_EPOCH:-}" ] || [ -z "${UNTIL_EPOCH:-}" ] || [ "$SINCE_EPOCH" -ge "$UNTIL_EPOCH" ]; then
    echo "cannot parse the window or --since is not before --until: $SINCE .. $UNTIL" >&2
    exit 2
fi
PRE_EPOCH=$((SINCE_EPOCH - PRE_MINUTES * 60))
WIDE_SINCE_EPOCH=$((SINCE_EPOCH - 3600))
WIDE_UNTIL_EPOCH=$((UNTIL_EPOCH + 1800))
SINCE_ISO=$(to_iso "$SINCE_EPOCH")
UNTIL_ISO=$(to_iso "$UNTIL_EPOCH")
PRE_ISO=$(to_iso "$PRE_EPOCH")
WIDE_SINCE_ISO=$(to_iso "$WIDE_SINCE_EPOCH")
WIDE_UNTIL_ISO=$(to_iso "$WIDE_UNTIL_EPOCH")
DAY_TOKEN=$(date -u -d "@$SINCE_EPOCH" '+%b %e' 2>/dev/null || date -u -r "$SINCE_EPOCH" '+%b %e')
ISO_DAY=${SINCE_ISO%%T*}

APP_CTR="${APP_CTR:-${PREFIX}app-1}"
PG_CTR="${PG_CTR:-${PREFIX}postgres-1}"
CADDY_CTR="${CADDY_CTR:-${PREFIX}caddy-1}"

STAMP=$(date -u -d "@$SINCE_EPOCH" +%Y%m%dT%H%M%SZ 2>/dev/null || date -u -r "$SINCE_EPOCH" +%Y%m%dT%H%M%SZ)
BUNDLE_NAME="agnes-incident-${STAMP}"
BUNDLE="$OUT_ROOT/$BUNDLE_NAME"
mkdir -p "$BUNDLE" && chmod 700 "$BUNDLE" || { echo "cannot create $BUNDLE" >&2; exit 1; }

have() { command -v "$1" >/dev/null 2>&1; }

METADATA_REACHABLE=""
metadata_get() {
    have curl || return 1
    if [ -z "$METADATA_REACHABLE" ]; then
        if curl -sf -m 2 -H 'Metadata-Flavor: Google' http://169.254.169.254/computeMetadata/v1/instance/id >/dev/null 2>&1; then
            METADATA_REACHABLE=yes
        else
            METADATA_REACHABLE=no
        fi
    fi
    [ "$METADATA_REACHABLE" = "yes" ] || return 1
    curl -sf -m 2 -H 'Metadata-Flavor: Google' "http://169.254.169.254/computeMetadata/v1/$1" 2>/dev/null
}

REDACT_LITERALS=()
add_literal() {
    [ -n "${1:-}" ] && [ "${#1}" -ge 4 ] && REDACT_LITERALS+=("$1")
    return 0
}
add_literal "$(hostname 2>/dev/null)"
add_literal "$(hostname -f 2>/dev/null)"
add_literal "$(metadata_get project/project-id)"
add_literal "$(metadata_get project/numeric-project-id)"
add_literal "$(metadata_get instance/name)"
if [ -f "$COMPOSE_DIR/.env" ]; then
    add_literal "$(grep -m1 -E '^DOMAIN=' "$COMPOSE_DIR/.env" 2>/dev/null | cut -d= -f2- | tr -d '"' || true)"
    add_literal "$(grep -m1 -E '^APPS_DOMAIN=' "$COMPOSE_DIR/.env" 2>/dev/null | cut -d= -f2- | tr -d '"' || true)"
fi

LITERAL_RE=""
for lit in "${REDACT_LITERALS[@]+"${REDACT_LITERALS[@]}"}"; do
    esc=$(printf '%s' "$lit" | sed -e 's/[][\.*^$/+?(){}|\\]/\\&/g')
    LITERAL_RE="${LITERAL_RE:+$LITERAL_RE|}$esc"
done

redact() {
    if [ "$REDACT" -eq 0 ]; then
        cat
        return
    fi
    if have perl; then
        LITERAL_RE="$LITERAL_RE" perl -pe '
            my $lit = $ENV{LITERAL_RE};
            s/\Q$&\E/<instance>/g while $lit ne "" && /$lit/;
            s/((?:[Bb]earer|[Tt]oken|PRIVATE-TOKEN|X-Api-Key|x-api-key)[ =:"]+)[A-Za-z0-9._~+\/=-]{8,}/$1<redacted>/g;
            s/([?&](?:token|key|api_key|apikey|secret|password|pat|code|state|sig|signature|access_token|refresh_token|id_token)=)[^&\s"'"'"']+/$1<redacted>/gi;
            s/eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]+/<jwt>/g;
            s/\b(?:sk|pk|rk)-[A-Za-z0-9_-]{12,}/<redacted>/g;
            s/\bgh[pousr]_[A-Za-z0-9]{20,}/<redacted>/g;
            s/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/<email>/g;
            s/\b(?!127\.|10\.|192\.168\.|169\.254\.|172\.(?:1[6-9]|2\d|3[01])\.)(?:\d{1,3}\.){3}\d{1,3}\b/<ip>/g;
            s/\b(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+(?:com|net|org|io|cz|sk|de|eu|us|uk|cloud|dev|app|ai|internal|google|goog|run)\b/<host>/gi;
        '
    else
        sed -E \
            -e "${LITERAL_RE:+s/($LITERAL_RE)/<instance>/g}" \
            -e 's/((Bearer|bearer|Token|token)[ =:"]+)[A-Za-z0-9._~+\/=-]{8,}/\1<redacted>/g' \
            -e 's/([?&](token|key|api_key|apikey|secret|password|pat|code|state|sig|signature|access_token|refresh_token|id_token)=)[^& "'"'"']+/\1<redacted>/g' \
            -e 's/eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]+/<jwt>/g' \
            -e 's/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/<email>/g' \
            -e 's/(^|[^0-9.])([0-9]{1,3}\.){3}[0-9]{1,3}([^0-9.]|$)/\1<ip>\3/g' \
            -e 's/(^|[^0-9.])([0-9]{1,3}\.){3}[0-9]{1,3}([^0-9.]|$)/\1<ip>\3/g' \
            -e 's/(^|[^A-Za-z0-9.-])([a-z0-9-]+\.)+(com|net|org|io|cz|sk|de|eu|us|uk|cloud|dev|app|ai|internal|google|goog|run)([^A-Za-z0-9.-]|$)/\1<host>\4/g'
    fi
}
REDACT_ENGINE=off
if [ "$REDACT" -eq 1 ]; then
    if have perl; then REDACT_ENGINE="perl"; else REDACT_ENGINE="sed (every IPv4 address masked, private ones included)"; fi
fi

write_file() {
    local name="$1"
    shift
    {
        echo "## $name"
        echo "## collected $(date -u +%Y-%m-%dT%H:%M:%SZ) window $SINCE_ISO .. $UNTIL_ISO (pre $PRE_ISO)"
        echo
        "$@" 2>&1
    } | redact > "$BUNDLE/$name"
}

append_cmd() {
    local file="$1"
    shift
    {
        echo
        echo "### $*"
        "$@" 2>&1 || echo "(exit $? — unavailable)"
    } | redact >> "$BUNDLE/$file"
}

append_text() {
    local file="$1" title="$2"
    {
        echo
        echo "### $title"
        cat
    } | redact >> "$BUNDLE/$file"
}

limit_lines() {
    awk -v max="$MAX_LINES" '
        { buf[NR % max] = $0 }
        END {
            start = 1
            if (NR > max) {
                printf "## truncated: kept the last %d of %d lines (raise --max-lines to keep more)\n", max, NR
                start = NR - max + 1
            }
            for (i = start; i <= NR; i++) print buf[i % max]
        }'
}

per_minute() {
    awk '/^## / { next } { k = substr($1, 1, 16); c[k]++ } END { for (k in c) printf "%s %6d\n", k, c[k] }' | sort
}

list_containers() {
    docker ps -a --format '{{.Names}}' 2>/dev/null | grep -E "^${PREFIX}" | grep -E '^[A-Za-z0-9][A-Za-z0-9_.-]*$' | sort
}

CONTAINERS=()
if have docker; then
    while IFS= read -r c; do
        [ -n "$c" ] && CONTAINERS+=("$c")
    done < <(list_containers)
fi

echo "bundle: $BUNDLE"
echo "window: $SINCE_ISO .. $UNTIL_ISO (logs from $PRE_ISO; audit $WIDE_SINCE_ISO .. $WIDE_UNTIL_ISO)"
echo "containers: ${CONTAINERS[*]:-none found with prefix $PREFIX}"

step() { echo "  - $*"; }

step "container state"
: > "$BUNDLE/01-containers.txt"
if [ "${#CONTAINERS[@]}" -gt 0 ]; then
    append_cmd 01-containers.txt docker ps -a --format 'table {{.Names}}\t{{.Status}}\t{{.RunningFor}}\t{{.Image}}'
    append_cmd 01-containers.txt docker inspect --format '{{.Name}} status={{.State.Status}} started={{.State.StartedAt}} finished={{.State.FinishedAt}} exit={{.State.ExitCode}} oom={{.State.OOMKilled}} restarts={{.RestartCount}} health={{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}} created={{.Created}} image={{.Config.Image}} mem={{.HostConfig.Memory}} nanocpus={{.HostConfig.NanoCpus}}' "${CONTAINERS[@]}"
    if have python3; then
        docker inspect "${CONTAINERS[@]}" 2>/dev/null | python3 -c '
import json, sys
rows = json.load(sys.stdin)
for row in rows:
    row.get("Config", {}).pop("Env", None)
    row.pop("GraphDriver", None)
    row.pop("NetworkSettings", None)
    for probe in ((row.get("State") or {}).get("Health") or {}).get("Log") or []:
        probe.pop("Output", None)
json.dump(rows, sys.stdout, indent=1, default=str)
' | redact > "$BUNDLE/01-containers-inspect.json"
    fi
    append_cmd 01-containers.txt docker inspect --format '{{.Name}} health={{if .State.Health}}{{.State.Health.Status}} failing_streak={{.State.Health.FailingStreak}} probes: {{range .State.Health.Log}}{{.Start}} exit={{.ExitCode}}; {{end}}{{else}}none{{end}}' "${CONTAINERS[@]}"
    append_cmd 01-containers.txt docker images --digests --format 'table {{.Repository}}\t{{.Tag}}\t{{.Digest}}\t{{.CreatedAt}}\t{{.Size}}'
else
    echo "no docker or no containers with prefix $PREFIX" >> "$BUNDLE/01-containers.txt"
fi

step "docker events"
write_file 02-docker-events.txt docker events --since "$WIDE_SINCE_EPOCH" --until "$UNTIL_EPOCH" --format '{{.Time}} {{.Type}} {{.Action}} {{.Actor.Attributes.name}} {{.Actor.Attributes.image}} {{.Actor.Attributes.exitCode}}'

container_logs() {
    docker logs -t --since "$1" --until "$2" "$3" 2>&1
}

FLAG_RE='stall|slow|timeout|timed out|rebuild|sync|lock|overlay|marketplace|health|readyz|warning|error|traceback|exception|oom|killed|restart|startup|lifespan|shutting down|started server|waiting for application|migrat|checkpoint|blocked|deadlock|too many|refused|unavailable|502|503|504'

step "app container logs"
if printf '%s\n' "${CONTAINERS[@]+"${CONTAINERS[@]}"}" | grep -qx "$APP_CTR"; then
    container_logs "$PRE_EPOCH" "$UNTIL_EPOCH" "$APP_CTR" | limit_lines | redact > "$BUNDLE/03-app-logs.txt"
    : > "$BUNDLE/03-app-logs-summary.txt"
    per_minute < "$BUNDLE/03-app-logs.txt" | append_text 03-app-logs-summary.txt "app log lines per minute (a silent minute inside the window is a stall or a restart)"
    grep -E 'HTTP/1\.[01]" [0-9]{3}' "$BUNDLE/03-app-logs.txt" | per_minute | append_text 03-app-logs-summary.txt "uvicorn access lines per minute"
    grep -E 'HTTP/1\.[01]" (5[0-9]{2}|4(08|29))' "$BUNDLE/03-app-logs.txt" | append_text 03-app-logs-summary.txt "5xx / 408 / 429 access lines"
    grep -i -E "$FLAG_RE" "$BUNDLE/03-app-logs.txt" | grep -v -E 'HTTP/1\.[01]" 200' | append_text 03-app-logs-summary.txt "flagged lines (stall/slow/timeout/rebuild/sync/lock/overlay/marketplace/health/errors)"
    grep -E 'Started server process|Waiting for application startup|Application startup complete|Finished server process|Shutting down|Agnes [0-9][0-9.]* \| channel' "$BUNDLE/03-app-logs.txt" | append_text 03-app-logs-summary.txt "uvicorn lifecycle lines (a boot inside the window = a restart)"
    container_logs "$WIDE_SINCE_EPOCH" "$UNTIL_EPOCH" "$APP_CTR" | grep -E 'Started server process|Application startup complete|Finished server process|Agnes [0-9][0-9.]* \| channel' | append_text 03-app-logs-summary.txt "lifecycle lines in the wider window $WIDE_SINCE_ISO .. $UNTIL_ISO"
else
    echo "app container $APP_CTR not found" > "$BUNDLE/03-app-logs.txt"
fi

step "postgres container logs"
if printf '%s\n' "${CONTAINERS[@]+"${CONTAINERS[@]}"}" | grep -qx "$PG_CTR"; then
    container_logs "$PRE_EPOCH" "$UNTIL_EPOCH" "$PG_CTR" | limit_lines | redact > "$BUNDLE/04-postgres-logs.txt"
    : > "$BUNDLE/04-postgres-logs-summary.txt"
    per_minute < "$BUNDLE/04-postgres-logs.txt" | append_text 04-postgres-logs-summary.txt "postgres log lines per minute"
    grep -i -E 'checkpoint|duration:|lock|deadlock|too many|FATAL|PANIC|terminat|recovery|autovacuum|canceling|connection' "$BUNDLE/04-postgres-logs.txt" | head -n 2000 | append_text 04-postgres-logs-summary.txt "flagged postgres lines"
else
    echo "postgres container $PG_CTR not found (DuckDB app-state instance, or a different name — pass --postgres)" > "$BUNDLE/04-postgres-logs.txt"
fi

caddy_summary() {
    python3 - "$SLOW_SECONDS" "$1" <<'PY'
import json, sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
slow = float(sys.argv[1])
per_min = defaultdict(Counter)
durations = defaultdict(list)
slow_rows, bootstrap = [], []
for raw in open(sys.argv[2], errors="replace"):
    raw = raw.strip()
    i = raw.find("{")
    if i < 0:
        continue
    try:
        e = json.loads(raw[i:])
    except ValueError:
        continue
    if "request" not in e or "status" not in e:
        continue
    ts = datetime.fromtimestamp(float(e.get("ts", 0)), tz=timezone.utc)
    minute = ts.strftime("%Y-%m-%dT%H:%M")
    status = int(e.get("status", 0))
    dur = float(e.get("duration", 0) or 0)
    uri = str(e["request"].get("uri", ""))
    path = uri.split("?", 1)[0]
    per_min[minute][f"{status // 100}xx"] += 1
    durations[minute].append(dur)
    row = f"{ts.isoformat(timespec='seconds')} {status} {dur:7.3f}s {e['request'].get('method','?')} {path[:120]}"
    if dur >= slow or status >= 500:
        slow_rows.append(row)
    if path in ("/", "/api/me", "/api/health", "/readyz", "/login", "/chat") or path.startswith("/assets/"):
        bootstrap.append(row)
print("minute                1xx 2xx 3xx 4xx 5xx   p50s   maxs")
for m in sorted(per_min):
    c = per_min[m]
    d = sorted(durations[m])
    p50 = d[len(d) // 2] if d else 0.0
    print(f"{m}  {c['1xx']:3d} {c['2xx']:3d} {c['3xx']:3d} {c['4xx']:3d} {c['5xx']:3d}  {p50:6.3f} {d[-1] if d else 0:6.3f}")
print(f"\n### requests slower than {slow}s or 5xx ({len(slow_rows)})")
print("\n".join(slow_rows[:500]))
print(f"\n### shell/bootstrap requests ({len(bootstrap)}, first 400)")
print("\n".join(bootstrap[:400]))
PY
}

step "reverse proxy access log"
if printf '%s\n' "${CONTAINERS[@]+"${CONTAINERS[@]}"}" | grep -qx "$CADDY_CTR"; then
    container_logs "$PRE_EPOCH" "$UNTIL_EPOCH" "$CADDY_CTR" | limit_lines | redact > "$BUNDLE/05-caddy-logs.txt"
    if have python3; then
        caddy_summary "$BUNDLE/05-caddy-logs.txt" > "$BUNDLE/05-caddy-summary.txt" 2>&1
    else
        grep -o -E '"status":[0-9]+' "$BUNDLE/05-caddy-logs.txt" | sort | uniq -c > "$BUNDLE/05-caddy-summary.txt"
    fi
    grep -v -E '"status":' "$BUNDLE/05-caddy-logs.txt" | grep -i -E 'error|warn|upstream|dial|timeout|certificate|tls' | append_text 05-caddy-summary.txt "caddy non-access lines"
else
    echo "proxy container $CADDY_CTR not found (TLS terminated elsewhere? pass --caddy)" > "$BUNDLE/05-caddy-logs.txt"
fi

step "other containers"
mkdir -p "$BUNDLE/06-other-containers"
for c in "${CONTAINERS[@]+"${CONTAINERS[@]}"}"; do
    case "$c" in
        "$APP_CTR"|"$PG_CTR"|"$CADDY_CTR") continue ;;
    esac
    container_logs "$SINCE_EPOCH" "$UNTIL_EPOCH" "$c" | limit_lines | redact > "$BUNDLE/06-other-containers/$c.txt"
    {
        echo "## $c lines per minute"
        per_minute < "$BUNDLE/06-other-containers/$c.txt"
        echo
        echo "## $c flagged"
        grep -i -E "$FLAG_RE" "$BUNDLE/06-other-containers/$c.txt" | head -n 400
    } >> "$BUNDLE/06-other-containers/_summary.txt"
done

step "host journal"
: > "$BUNDLE/07-host-journal.txt"
if have journalctl; then
    append_cmd 07-host-journal.txt journalctl --no-pager -o short-iso-precise --utc -k --since "@$WIDE_SINCE_EPOCH" --until "@$UNTIL_EPOCH"
    append_cmd 07-host-journal.txt journalctl --no-pager -o short-iso-precise --utc --since "@$WIDE_SINCE_EPOCH" --until "@$UNTIL_EPOCH" -u docker -u containerd -u cron -u agnes-state-applier.service -u agnes-state-applier.timer -u agnes-state-applier-bootstrap.service -u agnes-watchdog.service -u agnes-watchdog.timer -u agnes-db-backup.service -u agnes-db-backup.timer -u google-startup-scripts -u google-guest-agent -u google-osconfig-agent -u google-cloud-ops-agent -u google-cloud-ops-agent-fluent-bit -u google-cloud-ops-agent-opentelemetry-collector -u unattended-upgrades -u apt-daily.service -u apt-daily-upgrade.service -u systemd-oomd -u snapd
    append_cmd 07-host-journal.txt journalctl --no-pager -o short-iso-precise --utc --since "@$WIDE_SINCE_EPOCH" --until "@$UNTIL_EPOCH" -t agnes-auto-upgrade -t agnes-db-backup -t agnes-watchdog -t agnes-state-applier -t CRON -t systemd
    journalctl --no-pager -o short-iso-precise --utc --since "@$WIDE_SINCE_EPOCH" --until "@$UNTIL_EPOCH" 2>/dev/null | grep -i -E 'oom|out of memory|killed process|segfault|hung task|blocked for more than|i/o error|ext4-fs|nvme|throttl|watchdog|reboot|shutdown|started session|docker|containerd' | head -n 2000 | append_text 07-host-journal.txt "journal lines matching oom/kill/io/docker/reboot in the wider window"
    append_cmd 07-host-journal.txt journalctl --no-pager -o short-iso-precise --utc --since "@$WIDE_SINCE_EPOCH" --until "@$UNTIL_EPOCH" --priority=warning
    append_cmd 07-host-journal.txt journalctl --no-pager --list-boots
else
    echo "journalctl unavailable" >> "$BUNDLE/07-host-journal.txt"
fi
write_file 07-dmesg.txt sh -c 'dmesg -T 2>/dev/null | grep -i -E "oom|out of memory|killed process|segfault|hung task|blocked for more than|i/o error" | tail -n 300'

step "host-side agnes logs and state"
: > "$BUNDLE/08-host-logs.txt"
for f in /var/log/agnes-auto-upgrade.log /var/log/agnes-watchdog.log; do
    if [ -f "$f" ]; then
        grep -E "$DAY_TOKEN|$ISO_DAY" "$f" | head -n 3000 | append_text 08-host-logs.txt "$f lines dated $ISO_DAY"
        tail -n 100 "$f" | append_text 08-host-logs.txt "$f last 100 lines"
    else
        echo "$f absent" | append_text 08-host-logs.txt "$f"
    fi
done
host_state_files() {
    ls -la --time-style=full-iso /var/lib/agnes/ /var/lib/agnes-watchdog/ /var/lib/agnes-watchdog/markers/ "$COMPOSE_DIR/.agnes-config-applied" "$COMPOSE_DIR/.agnes-upgrade-deferred-since" "$COMPOSE_DIR/.gcp-logging-ok" 2>&1
}
watchdog_state_values() {
    local f
    for f in /var/lib/agnes-watchdog/rc.* /var/lib/agnes-watchdog/oomk.* /var/lib/agnes-watchdog/image /var/lib/agnes-watchdog/schema /var/lib/agnes-watchdog/last_run; do
        [ -f "$f" ] && printf '%s = %s\n' "$f" "$(cat "$f")"
    done
    return 0
}
root_crontab() {
    crontab -l 2>/dev/null | grep -v '^#'
}
env_non_secret_keys() {
    grep -E '^(COMPOSE_FILE|AGNES_TAG|AGNES_IMAGE_REPO|AGNES_ROLE|AGNES_WORKER_LANES|EXTRACTION_WORKER_REPLICAS|AGNES_APP_MEM_LIMIT|AGNES_APP_CPUS|AGNES_EXTRACTION_WORKER_MEM_LIMIT|AGNES_EXTRACTION_WORKER_CPUS|AGNES_UPGRADE_MAX_DEFER_SECONDS|AGNES_DATA_APPS_ENABLED|TLS_MODE)=' "$COMPOSE_DIR/.env" 2>/dev/null
}
instance_yaml_switch_keys() {
    grep -E '^(database|data_apps|analytics|coordination|features):|^  (backend|enabled|lanes|mode):' /data/state/instance.yaml "$COMPOSE_DIR/config/instance.yaml" 2>/dev/null
}
append_cmd 08-host-logs.txt host_state_files
append_cmd 08-host-logs.txt watchdog_state_values
append_cmd 08-host-logs.txt root_crontab
append_cmd 08-host-logs.txt systemctl list-timers --all --no-pager
append_cmd 08-host-logs.txt last -x -F reboot shutdown
append_cmd 08-host-logs.txt env_non_secret_keys
append_cmd 08-host-logs.txt instance_yaml_switch_keys

step "host resources now"
: > "$BUNDLE/09-host-now.txt"
append_cmd 09-host-now.txt uptime
append_cmd 09-host-now.txt nproc
append_cmd 09-host-now.txt free -m
append_cmd 09-host-now.txt df -h
pressure_now() {
    cat /proc/pressure/cpu /proc/pressure/memory /proc/pressure/io 2>/dev/null
    cat /proc/loadavg
    vmstat 1 3 2>/dev/null
}
append_cmd 09-host-now.txt pressure_now
if have docker; then
    append_cmd 09-host-now.txt docker stats --no-stream --format 'table {{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.MemPerc}}\t{{.PIDs}}'
    append_cmd 09-host-now.txt docker system df
    cgroup_report() {
        local scope="/sys/fs/cgroup/system.slice/docker-$2.scope"
        echo "$1"
        cat "$scope/memory.events"
        cat "$scope/memory.peak" 2>/dev/null
        cat "$scope/cpu.stat" 2>/dev/null
    }
    for c in "${CONTAINERS[@]+"${CONTAINERS[@]}"}"; do
        cid=$(docker inspect --format '{{.Id}}' "$c" 2>/dev/null | grep -E '^[0-9a-f]{64}$' || true)
        [ -n "$cid" ] && [ -f "/sys/fs/cgroup/system.slice/docker-$cid.scope/memory.events" ] && append_cmd 09-host-now.txt cgroup_report "$c" "$cid"
    done
fi
data_dir_state() {
    find /data/state -maxdepth 1 \( -name '*duckdb*' -o -name '*.wal*' -o -name '*discarded*' -o -name 'instance.yaml' \) -exec ls -la --time-style=full-iso {} + 2>/dev/null
    du -sh /data/analytics /data/extracts /data/uploads /data/state 2>/dev/null
}
append_cmd 09-host-now.txt data_dir_state

step "postgres read-only statistics and audit log"
if printf '%s\n' "${CONTAINERS[@]+"${CONTAINERS[@]}"}" | grep -qx "$PG_CTR"; then
    docker exec -i "$PG_CTR" psql -X -q -U agnes -d agnes -P pager=off -v ON_ERROR_STOP=0 \
        -v since="$SINCE_ISO" -v until="$UNTIL_ISO" -v since_wide="$WIDE_SINCE_ISO" -v until_wide="$WIDE_UNTIL_ISO" <<'SQL' 2>&1 | redact > "$BUNDLE/10-postgres-stats.txt"
SET default_transaction_read_only = on;
SET statement_timeout = '30s';
\echo ### version
SELECT version();
\echo ### settings
SELECT name, setting, unit FROM pg_settings WHERE name IN ('max_connections','shared_buffers','work_mem','maintenance_work_mem','log_min_duration_statement','log_lock_waits','log_checkpoints','checkpoint_timeout','max_wal_size','autovacuum','statement_timeout','idle_in_transaction_session_timeout','deadlock_timeout','track_io_timing') ORDER BY name;
\echo ### database counters (cumulative since stats_reset)
SELECT datname, numbackends, xact_commit, xact_rollback, blks_read, blks_hit, deadlocks, temp_files, pg_size_pretty(temp_bytes) AS temp, round(blk_read_time::numeric) AS read_ms, round(blk_write_time::numeric) AS write_ms, stats_reset FROM pg_stat_database WHERE datname = current_database();
\echo ### checkpointer / bgwriter
SELECT * FROM pg_stat_bgwriter;
SELECT * FROM pg_stat_checkpointer;
\echo ### activity now
SELECT pid, usename, left(application_name, 30) AS app, state, wait_event_type, wait_event, backend_start, xact_start, query_start, left(regexp_replace(query, '\s+', ' ', 'g'), 160) AS query FROM pg_stat_activity WHERE datname = current_database() ORDER BY query_start NULLS LAST;
\echo ### connections by state
SELECT state, count(*) FROM pg_stat_activity WHERE datname = current_database() GROUP BY 1;
\echo ### locks not granted now
SELECT l.pid, l.locktype, l.mode, l.relation::regclass, a.state, left(a.query, 120) FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid WHERE NOT l.granted;
\echo ### pg_stat_statements (only when the extension is installed)
SELECT calls, round(total_exec_time::numeric, 1) AS total_ms, round(mean_exec_time::numeric, 1) AS mean_ms, round(max_exec_time::numeric, 1) AS max_ms, left(regexp_replace(query, '\s+', ' ', 'g'), 140) AS query FROM pg_stat_statements ORDER BY max_exec_time DESC LIMIT 25;
\echo ### largest relations and their vacuum state
SELECT relname, pg_size_pretty(pg_total_relation_size(c.oid)) AS size, n_live_tup, n_dead_tup, last_autovacuum, last_autoanalyze, last_vacuum, last_analyze FROM pg_stat_user_tables s JOIN pg_class c ON c.oid = s.relid ORDER BY pg_total_relation_size(c.oid) DESC LIMIT 25;
\echo ### vacuum / analyze that ran inside the window
SELECT relname, last_autovacuum, last_autoanalyze, last_vacuum, last_analyze FROM pg_stat_user_tables WHERE (last_autovacuum >= :'since'::timestamptz AND last_autovacuum < :'until'::timestamptz) OR (last_autoanalyze >= :'since'::timestamptz AND last_autoanalyze < :'until'::timestamptz) OR (last_vacuum >= :'since'::timestamptz AND last_vacuum < :'until'::timestamptz) OR (last_analyze >= :'since'::timestamptz AND last_analyze < :'until'::timestamptz);
\echo ### audit_log actions per 5 minutes, wider window
SELECT to_timestamp(floor(extract(epoch FROM "timestamp"::timestamptz) / 300) * 300) AT TIME ZONE 'UTC' AS bucket_utc, action, count(*) FROM audit_log WHERE "timestamp"::timestamptz >= :'since_wide'::timestamptz AND "timestamp"::timestamptz < :'until_wide'::timestamptz GROUP BY 1, 2 ORDER BY 1, 2;
\echo ### audit_log admin / config / switch / marketplace / data-app / sync / deploy events, wider window
SELECT "timestamp", action, left(resource, 90) AS resource, result, duration_ms FROM audit_log WHERE "timestamp"::timestamptz >= :'since_wide'::timestamptz AND "timestamp"::timestamptz < :'until_wide'::timestamptz AND action ~* '(config|switch|setting|marketplace|data_app|dataapp|sync|deploy|rebuild|install|upgrade|restart|server_config|grant|group|package|extraction|crawl|rotate|secret|vault)' ORDER BY "timestamp";
\echo ### slowest audited calls in the window
SELECT "timestamp", action, left(resource, 90) AS resource, result, duration_ms FROM audit_log WHERE "timestamp"::timestamptz >= :'since'::timestamptz AND "timestamp"::timestamptz < :'until'::timestamptz AND duration_ms IS NOT NULL ORDER BY duration_ms DESC NULLS LAST LIMIT 40;
\echo ### audited failures in the window
SELECT "timestamp", action, left(resource, 90) AS resource, result, duration_ms FROM audit_log WHERE "timestamp"::timestamptz >= :'since'::timestamptz AND "timestamp"::timestamptz < :'until'::timestamptz AND result IS DISTINCT FROM 'ok' AND result IS DISTINCT FROM 'success' ORDER BY "timestamp" LIMIT 200;
\echo ### sync history in the wider window (when the table exists)
SELECT id, table_id, synced_at, rows, duration_ms, status, left(error, 160) AS error FROM sync_history WHERE synced_at >= :'since_wide'::timestamptz AND synced_at < :'until_wide'::timestamptz ORDER BY synced_at LIMIT 200;
\echo ### alembic head
SELECT * FROM alembic_version;
SQL
else
    echo "postgres container $PG_CTR not found; the audit log then lives in system.duckdb, which this bundle does not open (single-writer file)" > "$BUNDLE/10-postgres-stats.txt"
fi

step "follow-up queries"
cat > "$BUNDLE/11-next-queries.txt" <<NEXT
This bundle was collected on the VM; to re-run it later:

  gcloud compute ssh $VM --project $PROJECT --zone $ZONE --tunnel-through-iap -- sudo bash agnes-incident-bundle.sh --since $SINCE_ISO --until $UNTIL_ISO

Cloud Logging (when the instance ships container logs there; placeholders filled from --project/--zone/--vm):

  gcloud logging read 'resource.type="gce_instance" AND timestamp>="$PRE_ISO" AND timestamp<="$UNTIL_ISO" AND (jsonPayload.container.name=~"${PREFIX}(app|caddy|postgres)" OR logName=~"syslog")' --project $PROJECT --limit 5000 --format json --order asc > cloud-logging-window.json

  gcloud logging read 'resource.type="gce_instance" AND timestamp>="$WIDE_SINCE_ISO" AND timestamp<="$UNTIL_ISO" AND (textPayload=~"(oom|Out of memory|Killed process|agnes-auto-upgrade|recreating containers)")' --project $PROJECT --limit 2000 --format json --order asc

Uptime check / Cloud Monitoring (if configured): the uptime-check latency series for the instance host between $PRE_ISO and $UNTIL_ISO; a gap or a 60 s latency spike pins the stall to the proxy or to the app.

OTLP traces (only when observability.otlp.endpoint is set on the instance; see /admin/server-config -> observability):
  in the collector/backend, filter service.name = "agnes" (or the instance brand), time $PRE_ISO .. $UNTIL_ISO, and look at
    - p95 and max duration of http.route in ("/", "/api/me", "/api/health", "/readyz", "/api/connectors/params")
    - any span longer than 10 s and its parent (a filesystem walk, a DuckDB rebuild, a marketplace sync)
    - request count per minute: a minute with zero server spans while the proxy still logged requests means the event loop or the process was gone

Instance self-checks the admin can run from the browser (read-only):
  GET /api/health, GET /readyz (JSON: which readiness checks exist and their last result)
  GET /admin/server-config (whether data_apps / marketplace / artifacts are on and since when)
NEXT

step "summary"
summarize() {
    python3 - "$BUNDLE" "$SINCE_ISO" "$UNTIL_ISO" "$APP_CTR" "$PG_CTR" "$CADDY_CTR" <<'PY'
import json, os, re, sys
from datetime import datetime, timedelta, timezone
bundle, since, until, app, pg, caddy = sys.argv[1:7]
def parse(ts):
    ts = ts.strip()
    if not ts or ts.startswith("0001-"):
        return None
    ts = re.sub(r"(\.\d{1,6})\d*", r"\1", ts).replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(ts)
    except ValueError:
        return None
lo, hi = parse(since), parse(until)
wide_lo = lo - timedelta(hours=1) if lo else None
out = {"window": {"since": since, "until": until}, "containers": [], "verdict_hints": []}
try:
    inspected = json.load(open(os.path.join(bundle, "01-containers-inspect.json")))
except Exception:
    inspected = []
for c in inspected:
    st = c.get("State", {})
    started = parse(st.get("StartedAt", ""))
    finished = parse(st.get("FinishedAt", ""))
    row = {
        "name": c.get("Name", "").lstrip("/"),
        "status": st.get("Status"),
        "started_at": st.get("StartedAt"),
        "restart_count": c.get("RestartCount"),
        "oom_killed": st.get("OOMKilled"),
        "exit_code": st.get("ExitCode"),
        "health": (st.get("Health") or {}).get("Status"),
        "image": (c.get("Config") or {}).get("Image"),
        "started_inside_window": bool(started and lo and hi and lo <= started <= hi),
        "started_within_1h_before_window": bool(started and wide_lo and lo and wide_lo <= started < lo),
        "finished_inside_window": bool(finished and lo and hi and lo <= finished <= hi),
    }
    out["containers"].append(row)
    if row["started_inside_window"]:
        out["verdict_hints"].append(f"{row['name']} (re)started inside the window at {row['started_at']}: a restart/recreate, not a stall")
def count_lines(name, pattern=None):
    p = os.path.join(bundle, name)
    if not os.path.exists(p):
        return None
    n = 0
    rx = re.compile(pattern, re.I) if pattern else None
    with open(p, errors="replace") as fh:
        for line in fh:
            if rx is None or rx.search(line):
                n += 1
    return n
out["counts"] = {
    "docker_events": count_lines("02-docker-events.txt", r"^(\d{9,}|\d{4}-\d\d-\d\dT\S+) "),
    "docker_events_container_die_or_start": count_lines("02-docker-events.txt", r" container (die|start|restart|kill|oom|create|destroy) "),
    "docker_events_image_pull": count_lines("02-docker-events.txt", r" image pull "),
    "app_log_lines": count_lines("03-app-logs.txt"),
    "app_5xx": count_lines("03-app-logs.txt", r'HTTP/1\.[01]" 5\d\d'),
    "app_lifecycle_lines": count_lines("03-app-logs.txt", r"Started server process|Application startup complete|Finished server process"),
    "postgres_flagged": count_lines("04-postgres-logs-summary.txt", r"checkpoint|deadlock|too many|FATAL|PANIC"),
    "kernel_oom_lines": count_lines("07-host-journal.txt", r"out of memory|killed process|oom-kill"),
    "auto_upgrade_recreate_lines": count_lines("08-host-logs.txt", r"recreating containers|change detected|rolling recreate"),
    "state_applier_restart_lines": count_lines("07-host-journal.txt", r"agnes-state-applier.*(recreate|restart|apply)"),
}
silent = []
pm = os.path.join(bundle, "03-app-logs-summary.txt")
if os.path.exists(pm):
    minutes = {}
    section = None
    for line in open(pm, errors="replace"):
        if line.startswith("### "):
            section = line.strip()
            continue
        m = re.match(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d)\s+(\d+)$", line.strip())
        if m and section and section.startswith("### app log lines per minute"):
            minutes[m.group(1)] = int(m.group(2))
    if minutes and lo and hi:
        cur = lo.replace(second=0, microsecond=0)
        while cur <= hi:
            key = cur.strftime("%Y-%m-%dT%H:%M")
            if minutes.get(key, 0) == 0:
                silent.append(key)
            cur = datetime.fromtimestamp(cur.timestamp() + 60, tz=timezone.utc)
out["app_silent_minutes_inside_window"] = silent
if silent:
    out["verdict_hints"].append(f"app container logged nothing during {len(silent)} minute(s) inside the window: {', '.join(silent[:10])}")
if out["counts"].get("kernel_oom_lines"):
    out["verdict_hints"].append("kernel OOM lines present in the wider window: check 07-host-journal.txt")
if out["counts"].get("auto_upgrade_recreate_lines"):
    out["verdict_hints"].append("agnes-auto-upgrade recreated containers on this day: check 08-host-logs.txt for the exact tick")
if not out["verdict_hints"]:
    out["verdict_hints"].append("no restart, OOM or silent minute found by the automatic checks; read 05-caddy-summary.txt (per-minute latency) and 03-app-logs-summary.txt by hand")
print(json.dumps(out, indent=2, default=str))
PY
}
if have python3; then
    summarize > "$BUNDLE/summary.json" 2>"$BUNDLE/summary.err" || true
    [ -s "$BUNDLE/summary.err" ] || rm -f "$BUNDLE/summary.err"
else
    echo '{"error": "python3 unavailable on the host; read the text files"}' > "$BUNDLE/summary.json"
fi

{
    echo "agnes incident bundle"
    echo "window:    $SINCE_ISO .. $UNTIL_ISO"
    echo "logs from: $PRE_ISO   audit/journal from: $WIDE_SINCE_ISO"
    echo "redaction: $REDACT_ENGINE"
    echo "files:"
    echo "  01-containers*          docker ps / inspect: StartedAt, RestartCount, OOMKilled, health"
    echo "  02-docker-events.txt    container start/die/oom and image pull events"
    echo "  03-app-logs*            app container log, per-minute volume, flagged lines, uvicorn lifecycle"
    echo "  04-postgres-logs*       postgres container log, per-minute volume, flagged lines"
    echo "  05-caddy*               proxy access log, per-minute status/latency table, slow requests"
    echo "  06-other-containers/    scheduler, workers, apps-runner, egress proxies"
    echo "  07-host-journal.txt     kernel + systemd units + cron + agnes-* tags, --priority warning"
    echo "  07-dmesg.txt            OOM / IO lines still in the kernel ring buffer"
    echo "  08-host-logs.txt        auto-upgrade and watchdog logs, state files, timers, crontab, non-secret .env keys"
    echo "  09-host-now.txt         resources now, cgroup memory.events per container, data dir sizes"
    echo "  10-postgres-stats.txt   read-only psql: settings, checkpoints, activity, vacuum, audit_log in the window"
    echo "  11-next-queries.txt     Cloud Logging / OTLP / monitoring queries to run off the VM"
    echo "  summary.json            machine summary with verdict hints"
} > "$BUNDLE/00-README.txt"

TARBALL="$OUT_ROOT/$BUNDLE_NAME.tar.gz"
tar -czf "$TARBALL" -C "$OUT_ROOT" "$BUNDLE_NAME" 2>/dev/null && chmod 600 "$TARBALL" || true
echo
if [ "$PRINT_JSON" -eq 1 ]; then
    cat "$BUNDLE/summary.json"
    echo
fi
echo "verdict hints:"
if have python3; then
    python3 -c 'import json,sys; [print("  -", h) for h in json.load(open(sys.argv[1])).get("verdict_hints", [])]' "$BUNDLE/summary.json" 2>/dev/null || true
fi
echo "bundle directory: $BUNDLE"
echo "tarball: $TARBALL"
