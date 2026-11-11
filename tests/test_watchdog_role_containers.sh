#!/usr/bin/env bash
# Integration test for the role-container fleet awareness added to
# infra/modules/customer-instance/files/agnes-watchdog.sh (wave 2E task 4):
# the watchdog used to hardcode a single `agnes-app-1` container; it now
# enumerates every "role" container the host is actually running (via
# `docker compose ps`) and applies the existing incident signatures to
# EACH, naming the container in every alert, plus a new low-noise
# coordination-backend-unreachable signature.
#
# Stubs `docker` with a fake on PATH that records every invocation to a
# transcript file and serves canned `docker compose ps` / `docker logs` /
# `docker inspect` / `docker exec ... curl .../api/health` output, then
# drives the script through five scenarios:
#
#   A. Single-container topology — `docker compose ps` reports only `app`.
#      The one incident-bearing container is scanned and named in its
#      alert exactly like before the refactor.
#   B. Role-split (m-tier) fleet — worker/gateway/api1/api2 are ALL
#      scanned and named individually (including containers with no
#      incidents, proving the loop doesn't stop at the first hit), while
#      sidecars reported by the same `docker compose ps` call (redis,
#      postgres) are filtered out entirely — never even `docker logs`'d.
#   C. Coordination-backend-unreachable, redis configured — a container
#      logging 5x `CoordinationUnavailable` alerts (named); a sibling
#      container logging only 1x (below the low-noise threshold) does not.
#   D. Coordination-backend-unreachable, redis NOT configured — the same
#      5x `CoordinationUnavailable` log lines never alert at all (the
#      zero-config `memory` backend never raises this, so the signature
#      must stay gated on redis actually being configured).
#   E. Fallback path — `docker compose ps` reports nothing (e.g. cwd isn't
#      a resolvable compose project), but `agnes-app-1` is inspectable
#      directly: the legacy hardcoded name still gets scanned so an
#      unusual host never regresses to "nothing monitored".
#
# Run with: bash tests/test_watchdog_role_containers.sh
set -euo pipefail

repo_root=$(cd "$(dirname "$0")/.." && pwd)
script=$repo_root/infra/modules/customer-instance/files/agnes-watchdog.sh

fail() {
    echo "FAIL: $*"
    echo "--- transcript ---"
    cat "$transcript" 2>/dev/null || true
    echo "--- log file ---"
    cat "$tmp/var/log/agnes-watchdog.log" 2>/dev/null || true
    exit 1
}

# --- Shared fake `docker` builder ---------------------------------------
# Env read by the fake (set per-scenario before invoking the script):
#   FAKE_TOPOLOGY=single|role_split|empty   shape of `docker compose ps`
#   FAKE_API_LINES                          extra "<service> <name>" lines
#                                            appended for role_split
#   FAKE_EXISTING_CONTAINERS                space-separated names that a
#                                            no-args `docker inspect <n>`
#                                            existence probe succeeds for
#                                            (fallback-path scenario E)
#   FAKE_LOGS_DIR                           dir of "<container>.log" files
#                                            fed back verbatim by `docker
#                                            logs <container> --since ...`
#                                            (missing file = empty logs)
#   FAKE_JOBS                               "<service> <name> <state>
#                                            <exit>" lines served ONLY to
#                                            `docker compose ps -a`, the
#                                            one-shot-job probe (scenarios
#                                            F/G); unset = no job rows
build_fake_docker() {
    local dir=$1
    mkdir -p "$dir"
    cat > "$dir/docker" <<'FAKE'
#!/usr/bin/env bash
echo "docker $*" >> "$TRANSCRIPT"

if [ "${1:-}" = "compose" ]; then
    shift
    sub="${1:-}"
    shift || true
    case "$sub" in
        ps)
            # `docker compose ps -a --format '... {{.State}} {{.ExitCode}}'`
            # is the failed-one-shot-job probe, a different question from
            # the bare `ps` the role enumeration asks. Served from its own
            # fixture so a scenario can hold a broken migrate and a healthy
            # fleet at the same time (that combination is the whole point
            # of scenario G).
            if [ "${1:-}" = "-a" ]; then
                printf '%s\n' "${FAKE_JOBS:-}"
                exit 0
            fi
            case "${FAKE_TOPOLOGY:-single}" in
                role_split)
                    printf 'worker agnes-worker-1\n'
                    printf 'gateway agnes-gateway-1\n'
                    printf '%s\n' "${FAKE_API_LINES:-}"
                    printf 'redis agnes-redis-1\n'
                    printf 'postgres agnes-postgres-1\n'
                    ;;
                empty)
                    :
                    ;;
                extraction)
                    printf 'app agnes-app-1\n'
                    printf 'scheduler agnes-scheduler-1\n'
                    printf 'extraction-worker agnes-extraction-worker-1\n'
                    printf 'redis agnes-redis-1\n'
                    ;;
                *)
                    printf 'app agnes-app-1\n'
                    printf 'scheduler agnes-scheduler-1\n'
                    ;;
            esac
            exit 0
            ;;
        *)
            exit 0
            ;;
    esac
fi

case "${1:-}" in
    logs)
        shift
        ctr="$1"
        if [ -f "$FAKE_LOGS_DIR/$ctr.log" ]; then
            cat "$FAKE_LOGS_DIR/$ctr.log"
        fi
        exit 0
        ;;
    inspect)
        shift
        ctr="$1"; shift || true
        if [ "${1:-}" = "--format" ]; then
            fmt="$2"
            case "$fmt" in
                *RestartCount*) echo "0" ;;
                *Image*) echo "sha256:img-$ctr" ;;
                *Id*) echo "cid-$ctr" ;;
                *) echo "" ;;
            esac
            exit 0
        fi
        # No --format: existence probe used only by the fallback path.
        case " ${FAKE_EXISTING_CONTAINERS:-} " in
            *" $ctr "*) exit 0 ;;
            *) exit 1 ;;
        esac
        ;;
    exec)
        # docker exec <ctr> curl -sf -m 10 http://localhost:8000/api/health
        echo '{"status": "ok", "schema": {"current": 42}}'
        exit 0
        ;;
    *)
        exit 0
        ;;
esac
FAKE
    chmod +x "$dir/docker"

    # logger: no-op, just record.
    cat > "$dir/logger" <<'FAKE'
#!/usr/bin/env bash
shift  # -t
shift  # tag
echo "logger: $*" >> "$TRANSCRIPT"
FAKE
    chmod +x "$dir/logger"

    cat > "$dir/findmnt" <<'FAKE'
#!/usr/bin/env bash
echo "findmnt $*" >> "$TRANSCRIPT"
[ -n "${FAKE_MOUNT_SRC:-}" ] || exit 1
echo "$FAKE_MOUNT_SRC"
FAKE
    cat > "$dir/blkid" <<'FAKE'
#!/usr/bin/env bash
echo "${FAKE_BLKID_TYPE:-}"
FAKE
    cat > "$dir/blockdev" <<'FAKE'
#!/usr/bin/env bash
echo "${FAKE_DEV_BYTES:-0}"
FAKE
    cat > "$dir/tune2fs" <<'FAKE'
#!/usr/bin/env bash
echo "Block count:              ${FAKE_FS_BLOCKS:-0}"
echo "Block size:               ${FAKE_FS_BSIZE:-4096}"
FAKE
    cat > "$dir/resize2fs" <<'FAKE'
#!/usr/bin/env bash
echo "resize2fs $*" >> "$TRANSCRIPT"
[ "${FAKE_RESIZE_EXIT:-0}" -eq 0 ] || echo "resize2fs: New size smaller than minimum"
exit "${FAKE_RESIZE_EXIT:-0}"
FAKE
    chmod +x "$dir/findmnt" "$dir/blkid" "$dir/blockdev" "$dir/tune2fs" "$dir/resize2fs"
}

# --- Sandbox builder ------------------------------------------------------
# Same sed-a-copy technique as tests/test_db_backup_pg_canary.sh /
# tests/test_state_applier_host_script.sh: patch the absolute host paths
# the script hardcodes onto sandbox-local ones. COMPOSE_DIR and STATE are
# both overridable/sandboxed so no part of this test touches the real
# /opt/agnes, /var/lib, or /var/log.
make_sandboxed_script() {
    local tmp=$1
    local sandboxed=$tmp/agnes-watchdog.sh
    sed \
        -e "s|STATE=/var/lib/agnes-watchdog|STATE=$tmp/var/lib/agnes-watchdog|" \
        -e "s|DATA_DEV=/dev/disk/by-id/google-data|DATA_DEV=$tmp/google-data|" \
        -e "s|DATA_MNT=/data|DATA_MNT=$tmp/data|" \
        -e "s|/etc/agnes-watchdog.env|$tmp/etc/agnes-watchdog.env|g" \
        -e "s|>> /var/log/agnes-watchdog.log|>> $tmp/var/log/agnes-watchdog.log|" \
        "$script" > "$sandboxed"
    chmod +x "$sandboxed"
    echo "$sandboxed"
}

# Args: tmp_dir, env_stage
write_watchdog_env() {
    local dir=$1 stage=$2
    mkdir -p "$(dirname "$dir/etc/agnes-watchdog.env")"
    mkdir -p "$dir/etc"
    {
        echo "WEBHOOK_URL="
        echo "ENV_STAGE=$stage"
    } > "$dir/etc/agnes-watchdog.env"
}

run_scenario() {
    local name=$1
    tmp=$(mktemp -d)
    transcript=$tmp/transcript.log
    fake_logs_dir=$tmp/fake_logs
    mkdir -p "$fake_logs_dir" "$tmp/var/lib/agnes-watchdog" "$tmp/var/log"
    : > "$transcript"

    sandboxed=$(make_sandboxed_script "$tmp")
    fake_bin=$tmp/bin
    build_fake_docker "$fake_bin"
    write_watchdog_env "$tmp" "dev"

    # Pre-seed last_run so $SINCE comes from the state file, never from
    # `date -u -d '-5 min' ...` — that GNU-date flag isn't available on a
    # macOS dev laptop's BSD `date`, and production always has this file
    # populated after the very first tick anyway.
    echo "2026-01-01T00:00:00Z" > "$tmp/var/lib/agnes-watchdog/last_run"

    echo "--- scenario $name ---"
}

log_file() { cat "$tmp/var/log/agnes-watchdog.log" 2>/dev/null || true; }

# =====================================================================
# Scenario A: single-container topology — the one container is scanned
# and named in its alert, exactly like before the refactor.
# =====================================================================
run_scenario A
printf "terminate called\nterminate called\n" > "$fake_logs_dir/agnes-app-1.log"

TRANSCRIPT="$transcript" FAKE_LOGS_DIR="$fake_logs_dir" \
    FAKE_TOPOLOGY=single \
    AGNES_WATCHDOG_COMPOSE_DIR="$tmp" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed"

grep -qF "docker logs agnes-app-1 --since" "$transcript" \
    || fail "A: the single app container must be scanned"
log_file | grep -qF "CRASH[agnes-app-1]: 2x 'terminate called'" \
    || fail "A: crash-loop alert must name the container"
echo "OK: A — single-container topology still scans and names the one app container"
rm -rf "$tmp"

# =====================================================================
# Scenario B: role-split fleet — every role container is scanned and
# named individually (including containers with no incidents); sidecars
# (redis, postgres) reported by the same `docker compose ps` call are
# filtered out and never even `docker logs`'d.
# =====================================================================
run_scenario B
printf "terminate called\nterminate called\n" > "$fake_logs_dir/agnes-worker-1.log"
printf "database has been invalidated\n" > "$fake_logs_dir/agnes-api2-1.log"

TRANSCRIPT="$transcript" FAKE_LOGS_DIR="$fake_logs_dir" \
    FAKE_TOPOLOGY=role_split \
    FAKE_API_LINES=$'api1 agnes-api1-1\napi2 agnes-api2-1' \
    AGNES_WATCHDOG_COMPOSE_DIR="$tmp" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed"

for ctr in agnes-worker-1 agnes-gateway-1 agnes-api1-1 agnes-api2-1; do
    grep -qF "docker logs $ctr --since" "$transcript" \
        || fail "B: $ctr must be scanned (role container)"
done
grep -qF "docker logs agnes-redis-1" "$transcript" \
    && fail "B: redis is not a role container and must never be docker-logs'd"
grep -qF "docker logs agnes-postgres-1" "$transcript" \
    && fail "B: postgres is not a role container and must never be docker-logs'd"

log_file | grep -qF "CRASH[agnes-worker-1]: 2x 'terminate called'" \
    || fail "B: worker's crash-loop alert must be named"
log_file | grep -qF "ZOMBIE[agnes-api2-1]: 1x 'database has been invalidated'" \
    || fail "B: api2's zombie-db alert must be named"
log_file | grep -qF "CRASH[agnes-gateway-1]" \
    && fail "B: gateway had no incident — must not alert"
log_file | grep -qF "CRASH[agnes-api1-1]" \
    && fail "B: api1 had no incident — must not alert"
echo "OK: B — every role container scanned+named individually; sidecars filtered out"
rm -rf "$tmp"

# =====================================================================
# Scenario C: coordination-backend-unreachable, redis configured — a
# container logging 5x CoordinationUnavailable alerts (named); a sibling
# logging only 1x (below the low-noise threshold) does not.
# =====================================================================
run_scenario C
mkdir -p "$tmp/config"
printf 'coordination:\n  backend: redis\n' > "$tmp/config/instance.mtier.yaml"
printf 'CoordinationUnavailable\n%.0s' {1..5} > "$fake_logs_dir/agnes-api1-1.log"
printf "CoordinationUnavailable\n" > "$fake_logs_dir/agnes-gateway-1.log"

TRANSCRIPT="$transcript" FAKE_LOGS_DIR="$fake_logs_dir" \
    FAKE_TOPOLOGY=role_split \
    FAKE_API_LINES=$'api1 agnes-api1-1\napi2 agnes-api2-1' \
    AGNES_WATCHDOG_COMPOSE_DIR="$tmp" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed"

log_file | grep -qF "COORDINATION[agnes-api1-1]: 5x 'CoordinationUnavailable'" \
    || fail "C: 5x CoordinationUnavailable with redis configured must alert, named"
log_file | grep -qF "COORDINATION[agnes-gateway-1]" \
    && fail "C: a single CoordinationUnavailable hit is below the low-noise threshold — must not alert"
echo "OK: C — coordination-backend alert fires past the low-noise threshold, named; a single blip does not"
rm -rf "$tmp"

# =====================================================================
# Scenario D: coordination-backend-unreachable, redis NOT configured —
# the same 5x CoordinationUnavailable never alerts (signature must stay
# gated on redis actually being configured; the zero-config `memory`
# backend never raises this in the first place).
# =====================================================================
run_scenario D
printf 'CoordinationUnavailable\n%.0s' {1..5} > "$fake_logs_dir/agnes-app-1.log"

TRANSCRIPT="$transcript" FAKE_LOGS_DIR="$fake_logs_dir" \
    FAKE_TOPOLOGY=single \
    AGNES_WATCHDOG_COMPOSE_DIR="$tmp" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed"

log_file | grep -qF "COORDINATION[" \
    && fail "D: without redis configured, CoordinationUnavailable must never alert"
echo "OK: D — coordination-backend signature stays gated on redis actually being configured"
rm -rf "$tmp"

# =====================================================================
# Scenario E: fallback path — `docker compose ps` reports nothing, but
# `agnes-app-1` is directly inspectable: the legacy hardcoded name still
# gets scanned so an unusual host never regresses to "nothing monitored".
# =====================================================================
run_scenario E
printf "terminate called\n" > "$fake_logs_dir/agnes-app-1.log"

TRANSCRIPT="$transcript" FAKE_LOGS_DIR="$fake_logs_dir" \
    FAKE_TOPOLOGY=empty \
    FAKE_EXISTING_CONTAINERS="agnes-app-1" \
    AGNES_WATCHDOG_COMPOSE_DIR="$tmp" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed"

grep -qF "docker inspect agnes-app-1" "$transcript" \
    || fail "E: the fallback existence probe must be attempted"
grep -qF "docker logs agnes-app-1 --since" "$transcript" \
    || fail "E: the fallback-discovered container must still be scanned"
log_file | grep -qF "CRASH[agnes-app-1]: 1x 'terminate called'" \
    || fail "E: the fallback-discovered container's alert must be named"
echo "OK: E — fallback path still finds and scans agnes-app-1 when compose ps yields nothing"
rm -rf "$tmp"

# =====================================================================
# Scenario F: extraction-lane topology (customer-instance module opt-in) —
# `extraction-worker` is a role container (it runs the app image with
# AGNES_ROLE=worker) so it is scanned and named; redis coordination is
# declared via the .env AGNES_COORDINATION_BACKEND override rather than any
# instance*.yaml (the module writes the env form so it never touches the
# applier-owned instance.yaml), and the coordination signature must fire
# off that declaration alone. The redis sidecar itself stays filtered out.
# =====================================================================
run_scenario F
printf 'AGNES_COORDINATION_BACKEND=redis\n' > "$tmp/.env"
printf 'CoordinationUnavailable\n%.0s' {1..5} > "$fake_logs_dir/agnes-extraction-worker-1.log"

TRANSCRIPT="$transcript" FAKE_LOGS_DIR="$fake_logs_dir" \
    FAKE_TOPOLOGY=extraction \
    AGNES_WATCHDOG_COMPOSE_DIR="$tmp" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed"

grep -qF "docker logs agnes-extraction-worker-1 --since" "$transcript" \
    || fail "F: extraction-worker must be scanned (role container)"
grep -qF "docker logs agnes-redis-1" "$transcript" \
    && fail "F: redis is not a role container and must never be docker-logs'd"
log_file | grep -qF "COORDINATION[agnes-extraction-worker-1]: 5x 'CoordinationUnavailable'" \
    || fail "F: env-declared redis (AGNES_COORDINATION_BACKEND in .env) must gate the coordination signature ON"
echo "OK: F — extraction-worker scanned+named; .env AGNES_COORDINATION_BACKEND=redis arms the coordination signature"
rm -rf "$tmp"

# =====================================================================
# Scenario G: strict boot blocked by a failed one-shot job. `migrate`
# exited 1, so app/scheduler never left `Created` and the role fleet is
# empty. Before this signature existed the ONLY alert was "no agnes role
# containers found" — the symptom, with the cause sitting unread in the
# migrate container's log. The alert must now name the job, its exit
# code, and the exception line; and the sibling job that exited 0 must
# stay silent.
# =====================================================================
run_scenario G
cat > "$fake_logs_dir/agnes-migrate-1.log" <<'LOG'
INFO  [alembic.runtime.migration] Running upgrade 0096_users_kind -> 0096_resource_grants_source
Traceback (most recent call last):
  File "/usr/local/bin/alembic", line 10, in <module>
    sys.exit(main())
sqlalchemy.exc.ProgrammingError: (psycopg.errors.DuplicateColumn) column "source" of relation "resource_grants" already exists
[SQL: ALTER TABLE resource_grants ADD COLUMN source VARCHAR]
(Background on this error at: https://sqlalche.me/e/20/f405)
LOG

TRANSCRIPT="$transcript" FAKE_LOGS_DIR="$fake_logs_dir" \
    FAKE_TOPOLOGY=empty \
    FAKE_JOBS='migrate agnes-migrate-1 exited 1
data-migrate agnes-data-migrate-1 exited 0' \
    AGNES_WATCHDOG_COMPOSE_DIR="$tmp" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed"

log_file | grep -qF "JOB-FAILED[agnes-migrate-1]: one-shot job exited 1" \
    || fail "G: a one-shot job left at a non-zero exit must alert, naming the job and the code"
log_file | grep -qF "DuplicateColumn" \
    || fail "G: the alert must carry the cause read out of the job's own log, not just the exit code"
log_file | grep -qF "JOB-FAILED[agnes-data-migrate-1]" \
    && fail "G: a one-shot job that exited 0 must never alert"
echo "OK: G — failed migrate alerts with its exit code and exception line; the exit-0 sibling stays silent"
rm -rf "$tmp"

# =====================================================================
# Scenario H: the silent-drift shape, and the reason this signature is
# not merely a better message on scenario G. The app is still UP from
# before the upgrade, so the fleet is healthy and every pre-existing
# check passes — while each upgrade tick re-runs a migrate that keeps
# failing. This state ran undetected for two days on a live instance and
# produced no alert of any kind; it must now produce one.
# =====================================================================
run_scenario H
printf 'INFO: nothing wrong here\n' > "$fake_logs_dir/agnes-app-1.log"
printf 'alembic.script.revision.ResolutionError: no such revision\n' \
    > "$fake_logs_dir/agnes-migrate-1.log"

TRANSCRIPT="$transcript" FAKE_LOGS_DIR="$fake_logs_dir" \
    FAKE_TOPOLOGY=single \
    FAKE_JOBS='migrate agnes-migrate-1 exited 255' \
    AGNES_WATCHDOG_COMPOSE_DIR="$tmp" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed"

log_file | grep -qF "CONTAINER: no agnes role containers found" \
    && fail "H: the fleet is healthy — the empty-fleet alert must not be what carries this"
log_file | grep -qF "JOB-FAILED[agnes-migrate-1]: one-shot job exited 255" \
    || fail "H: a failing migrate behind a HEALTHY fleet must alert — this is the two-day silence"
log_file | grep -qF "ResolutionError" \
    || fail "H: the alert must carry the cause"
echo "OK: H — failing migrate behind a healthy fleet alerts instead of going silent"
rm -rf "$tmp"

run_grow_scenario() {
    TRANSCRIPT="$transcript" FAKE_LOGS_DIR="$fake_logs_dir" \
        FAKE_TOPOLOGY=single \
        AGNES_WATCHDOG_COMPOSE_DIR="$tmp" \
        PATH="$fake_bin:$PATH" \
        bash "$sandboxed"
}

run_scenario I
touch "$tmp/sdb"
ln -s "$tmp/sdb" "$tmp/google-data"
FAKE_MOUNT_SRC="$tmp/sdb" FAKE_BLKID_TYPE=ext4 \
    FAKE_DEV_BYTES=$((50 * 1073741824)) FAKE_FS_BLOCKS=$((20 * 262144)) FAKE_FS_BSIZE=4096 \
    run_grow_scenario
grep -qF "resize2fs $tmp/sdb" "$transcript" \
    || fail "I: a device larger than its filesystem must be grown, resolved through the by-id symlink"
log_file | grep -qF "DISK: $tmp/data grew from 20480 MiB to 51200 MiB" \
    || fail "I: the growth must be reported once as an info line"
echo "OK: I — a device larger than its filesystem is grown online and reported"
rm -rf "$tmp"

run_scenario J
FAKE_MOUNT_SRC="$tmp/google-data" FAKE_BLKID_TYPE=ext4 \
    FAKE_DEV_BYTES=$((20 * 1073741824 + 1048576)) FAKE_FS_BLOCKS=$((20 * 262144)) FAKE_FS_BSIZE=4096 \
    run_grow_scenario
grep -qF "resize2fs" "$transcript" \
    && fail "J: a filesystem within the slack of its device must not be touched"
echo "OK: J — sizes that agree within the slack leave resize2fs alone"
rm -rf "$tmp"

run_scenario K
FAKE_MOUNT_SRC="$tmp/google-data" FAKE_BLKID_TYPE=ext4 \
    FAKE_DEV_BYTES=$((50 * 1073741824)) FAKE_FS_BLOCKS=$((20 * 262144)) FAKE_FS_BSIZE=4096 \
    FAKE_RESIZE_EXIT=1 run_grow_scenario
log_file | grep -qF "DISK-GROW: resize2fs failed on $tmp/google-data" \
    || fail "K: a failing resize2fs must alert, naming the device"
log_file | grep -qF "New size smaller than minimum" \
    || fail "K: the alert must carry resize2fs's own last line"
[ -f "$tmp/var/lib/agnes-watchdog/markers/disk-grow" ] \
    || fail "K: the failure must write the disk-grow marker"
echo "OK: K — a failing resize2fs alerts with its message and writes the marker; the tick completes"
rm -rf "$tmp"

run_scenario L
FAKE_MOUNT_SRC="$tmp/other-device" FAKE_BLKID_TYPE=ext4 \
    FAKE_DEV_BYTES=$((50 * 1073741824)) FAKE_FS_BLOCKS=$((20 * 262144)) FAKE_FS_BSIZE=4096 \
    run_grow_scenario
grep -qF "resize2fs" "$transcript" \
    && fail "L: /data mounted from another device must never be resized"
rm -rf "$tmp"
run_scenario L2
FAKE_MOUNT_SRC="$tmp/google-data" FAKE_BLKID_TYPE=xfs \
    FAKE_DEV_BYTES=$((50 * 1073741824)) FAKE_FS_BLOCKS=$((20 * 262144)) FAKE_FS_BSIZE=4096 \
    run_grow_scenario
grep -qF "resize2fs" "$transcript" \
    && fail "L: a device that is not ext4 must never be resized"
echo "OK: L — a foreign mount source or a non-ext4 device is never resized"
rm -rf "$tmp"

echo "OK"
