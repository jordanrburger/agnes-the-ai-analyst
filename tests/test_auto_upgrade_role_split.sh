#!/usr/bin/env bash
# Integration test for the role-split (m-tier) sequential /readyz-gated
# rolling recreate added to scripts/ops/agnes-auto-upgrade.sh, plus the
# data-refresh-job sync-defer probe.
#
# Stubs `docker`, `curl`, `logger`, and `flock` with fakes on PATH that
# record every invocation to a transcript file, then drives the script
# through six scenarios:
#
#   A. Single-container topology (no worker/gateway/apiN services in the
#      resolved compose config) — the ORIGINAL one-shot `docker compose
#      up -d` recreate must run byte-for-byte unchanged; no `--no-deps`
#      anywhere.
#   B. Role-split topology, healthy — worker+gateway recreate together
#      first, then api1 (ready immediately) then api2 (503-then-200,
#      polled 3x) recreate ONE AT A TIME, each fully readyz-gated before
#      the next is even touched. Overall exit 0, no alert.
#   C. Role-split topology, 3 replicas, api2 persistently unready — api1
#      recreates+readies, api2 recreates but never reports ready within
#      the bounded timeout: the rollout ABORTS (non-zero exit + webhook
#      alert) and api3 is NEVER recreated (stays on the previous image).
#   D. Sync-defer (existing behavior preserved): /api/sync/status reports
#      locked=true — the script defers the recreate entirely.
#   E. Sync-defer (new behavior): /api/sync/status reports locked=false
#      but GET /api/jobs?kind=data-refresh&status=running returns a
#      running job (worker-side sync under role-split) — the script must
#      still defer, and must authenticate the jobs call with
#      `Authorization: Bearer $SCHEDULER_API_TOKEN`.
#   F. Fail-open: SCHEDULER_API_TOKEN is unset — the jobs probe must never
#      even be attempted, and (with no other busy signal) the recreate
#      proceeds normally.
#   G. Role-split topology, worker+gateway recreate itself hard-fails
#      (`docker compose up -d --no-deps worker gateway` exits non-zero) —
#      the rollout must ABORT (non-zero exit + webhook alert) WITHOUT ever
#      recreating any api replica.
#   I. Host-artifact refresh from the pinned image: config files + the
#      script itself come out of the image's /opt/agnes-host/ via
#      docker create/cp — no network fetch of the source repo — and an
#      extracted config change alone (equal image ids) triggers the
#      recreate and the self-update.
#   J. Extract container cannot be created (image not pullable, not in
#      the local store) — the tick degrades to WARN-and-keep-existing:
#      no file touched, no recreate, exit 0, still no network fetch.
#   K. APPS_SUBDOMAIN_BASE is set (data-app subdomains configured). The
#      Caddyfile.apps-subdomain vhost fragment must ALSO come out of the
#      pinned image, and the whole tick must survive `set -u`: an earlier
#      revision left a `$RAW_BASE` reference behind in this block after
#      the variable's definition was deleted, so on exactly these VMs the
#      tick aborted before the recreate AND before the self-update —
#      auto-upgrade stopped dead, unrecoverably (the self-update is what
#      would have shipped the fix).
#   L. APPS_SUBDOMAIN_BASE is set but no extract container is available —
#      the fragment refresh must degrade like every other artifact
#      (WARN, keep the existing copy, still wire the Caddyfile from it),
#      never abort the tick and never fall back to a network fetch.
#
# Run with: bash tests/test_auto_upgrade_role_split.sh
set -euo pipefail

repo_root=$(cd "$(dirname "$0")/.." && pwd)
script=$repo_root/scripts/ops/agnes-auto-upgrade.sh
runtime_python=$(command -v python3)

group_names=(basic gc-defer host-artifacts provider native handoff spa-assets)
declare -A section_group=(
    [A]=basic [B]=basic [C]=basic [C2]=basic [D]=basic [E]=basic [F]=basic [G]=basic
    [H]=gc-defer [M]=gc-defer [N]=gc-defer [O]=gc-defer [P]=gc-defer [Q]=gc-defer
    [I]=host-artifacts [J]=host-artifacts [K]=host-artifacts [L]=host-artifacts
    [R]=host-artifacts [S]=host-artifacts [T]=host-artifacts [U]=host-artifacts
    [P2]=host-artifacts
    [provider]=provider
    [native]=native [native-no-drift-missing]=native
    [handoff]=handoff [resolver-callers]=handoff
    [spa-assets]=spa-assets [spa-startup]=spa-assets
)
declare -A sections_seen=()
sections_run=0
scenarios_run=0

if [ "$#" -eq 0 ]; then
    for each_group in "${group_names[@]}"; do
        "${BASH:-bash}" "$0" "$each_group" || exit 1
    done
    echo "OK"
    exit 0
fi
if [ "$1" = "--list-groups" ]; then
    printf '%s\n' "${group_names[@]}"
    exit 0
fi
group=$1
case " ${group_names[*]} " in
    *" $group "*) ;;
    *) echo "FAIL: unknown group '$group' (known: ${group_names[*]})"; exit 1 ;;
esac

scenario_selected() {
    local id=$1
    local owner=${section_group[$id]:-}
    if [ -z "$owner" ]; then
        echo "FAIL: scenario section '$id' is not assigned to any group"
        exit 1
    fi
    sections_seen[$id]=1
    if [ "$owner" = "$group" ]; then
        sections_run=$((sections_run + 1))
        return 0
    fi
    return 1
}

fail() {
    echo "FAIL: $*"
    echo "--- transcript ---"
    cat "$transcript" 2>/dev/null || true
    exit 1
}

line_num() {
    # First transcript line number containing the fixed-string pattern, or
    # empty if absent.
    grep -n -F -- "$1" "$transcript" 2>/dev/null | head -1 | cut -d: -f1
}

# --- Shared fake-bin builder --------------------------------------------
# Env read by the fakes (set per-scenario before invoking the script):
#   FAKE_TAG_ID / FAKE_RUNNING_IMAGE_ID   image-drift inputs (differ by default)
#   FAKE_TOPOLOGY=role_split|single       `docker compose config --services` shape
#   FAKE_API_REPLICA_LIST                 newline-separated apiN service names
#   FAKE_SYNC_LOCKED=1                    /api/sync/status -> locked:true
#   FAKE_DATA_REFRESH_RUNNING=1           /api/jobs -> one running data-refresh job
#   FAKE_READYZ_FAIL_COUNT_<svc>=N        that replica's /readyz fails N times, then ready
#   FAKE_READYZ_ALWAYS_FAIL_<svc>=1       that replica's /readyz never reports ready
build_fake_bin() {
    local dir=$1
    mkdir -p "$dir"
    printf '#!/usr/bin/env bash\nexec %q "$@"\n' "$runtime_python" > "$dir/runtime-python"
    printf '#!/usr/bin/env bash\nexec %q -S "$@"\n' "$runtime_python" > "$dir/python3"
    chmod +x "$dir/python3" "$dir/runtime-python"

    cat > "$dir/docker" <<'FAKE'
#!/usr/bin/env bash
echo "docker $*" >> "$TRANSCRIPT"

if [ "${1:-}" = "compose" ]; then
    shift
    while [ "${1:-}" = "--profile" ]; do
        shift 2
    done
    sub="${1:-}"
    shift || true
    case "$sub" in
        pull)
            exit 0
            ;;
        config)
            if [ "${FAKE_TOPOLOGY:-single}" = "role_split" ]; then
                printf 'worker\ngateway\nredis\ncaddy-mtier\n'
                printf '%s\n' "$FAKE_API_REPLICA_LIST"
            else
                printf 'app\nscheduler\n'
            fi
            [ "${FAKE_HAS_MIGRATE:-0}" = "1" ] && printf 'migrate\npostgres\n'
            [ "${FAKE_HAS_APPS:-0}" = "1" ] && printf 'apps-runner\n'
            [ "${FAKE_HAS_CADDY:-0}" = "1" ] && printf 'caddy\n'
            exit 0
            ;;
        run)
            case "$*" in
                *'gateway python -c'*|*'app python -c'*) exit "${FAKE_NATIVE_PROBE_RC:-0}" ;;
            esac
            echo "migration-output-marker"
            exit "${FAKE_MIGRATE_RC:-0}"
            ;;
        ps)
            if [ "${FAKE_CID_PER_SERVICE:-0}" = "1" ]; then
                svc="${*: -1}"
                stopped_var="FAKE_STOPPED_${svc//-/_}"
                [ "${!stopped_var:-0}" = "1" ] || echo "cid_$svc"
                exit 0
            fi
            echo "${FAKE_RUNNING_CID:-runningcid123}"
            exit 0
            ;;
        exec)
            if [ "${1:-}" = "-T" ]; then shift; fi
            svc="${1:-}"
            counter_file="$READYZ_STATE_DIR/readyz_calls_$svc"
            count=0
            [ -f "$counter_file" ] && count=$(cat "$counter_file")
            count=$((count + 1))
            echo "$count" > "$counter_file"

            fail_count_var="FAKE_READYZ_FAIL_COUNT_${svc//[^A-Za-z0-9_]/_}"
            always_fail_var="FAKE_READYZ_ALWAYS_FAIL_${svc//[^A-Za-z0-9_]/_}"
            fail_count=${!fail_count_var:-0}
            always_fail=${!always_fail_var:-0}

            if [ "$always_fail" = "1" ]; then
                exit 22
            fi
            if [ "$count" -le "$fail_count" ]; then
                exit 22
            fi
            printf '{"status": "ready"}\n'
            exit 0
            ;;
        up)
            up_svc="${!#}"
            up_rc_var="FAKE_COMPOSE_UP_RC_${up_svc//[^A-Za-z0-9_]/_}"
            exit "${!up_rc_var:-${FAKE_COMPOSE_UP_RC:-0}}"
            ;;
        *)
            exit 0
            ;;
    esac
else
    case "${1:-}" in
        run)
            [ "${FAKE_PROVIDER_RUNTIME_RC:-0}" = 0 ] || exit "$FAKE_PROVIDER_RUNTIME_RC"
            state_path=""
            while [ "$#" -gt 0 ]; do
                case "$1" in
                    --mount)
                        state_mount="${2#type=bind,src=}"
                        state_path="${state_mount%%,dst=*}"
                        state_mount="${state_mount#*,dst=}"
                        state_mount="${state_mount%,readonly}"
                        shift 2
                        ;;
                    -) shift; break ;;
                    *) shift ;;
                esac
            done
            if [ -n "$state_path" ]; then
                case "${1:-}" in
                    "$state_mount"/*) config_path="$state_path${1#"$state_mount"}" ;;
                    *) exit 125 ;;
                esac
                if [ -L "$config_path" ]; then
                    link_target=$(readlink "$config_path")
                    case "$link_target" in
                        "$state_mount"/*) config_path="$state_path${link_target#"$state_mount"}" ;;
                        /*)
                            config_path="$READYZ_STATE_DIR/unmounted-instance.yaml"
                            ln -s "$READYZ_STATE_DIR/unmounted-target.yaml" "$config_path"
                            ;;
                    esac
                fi
                python_args=()
                [ "${FAKE_PROVIDER_MISSING_YAML:-0}" = 1 ] && python_args+=(-S)
                exec "$(dirname "$0")/runtime-python" "${python_args[@]}" - "$config_path"
            fi
            exit 0
            ;;
        images)
            echo "${FAKE_TAG_ID:-sha256:newimage000}"
            exit 0
            ;;
        ps)
            [ "${FAKE_GC_PS_FAIL:-0}" = "1" ] && exit 1
            [ -n "${FAKE_GC_IN_USE:-}" ] && printf 'gc-container\n'
            exit 0
            ;;
        inspect)
            if [ "${2:-}" = "-f" ] && [ "${3:-}" = "{{.Image}}" ]; then
                printf '%s\n' ${FAKE_GC_IN_USE:-}
                exit 0
            fi
            cid="${*: -1}"
            if [ "$cid" = "${FAKE_EXTRACT_CID:-}" ] && [ -n "${FAKE_EXTRACT_IMAGE_ID:-}" ]; then
                printf '%s\n' "$FAKE_EXTRACT_IMAGE_ID"
                exit 0
            fi
            if [ "${cid#cid_}" != "$cid" ]; then
                image_var="FAKE_IMAGE_${cid#cid_}"
                image_var="${image_var//-/_}"
                echo "${!image_var:-${FAKE_RUNNING_IMAGE_ID:-sha256:oldimage000}}"
                exit 0
            fi
            echo "${FAKE_RUNNING_IMAGE_ID:-sha256:oldimage000}"
            exit 0
            ;;
        image)
            if [ "${2:-}" = "inspect" ] && [ "${3:-}" = "agnes-chat-sandbox:latest" ]; then
                [ "${FAKE_SANDBOX_MISSING:-0}" != "1" ] || exit 1
                printf '[{"Config":{"Labels":{"agnes.chat-sandbox.contract":"9"}}}]\n'
                exit 0
            fi
            if [ -n "${FAKE_GC_IMAGES:-}" ]; then
                last="${*: -1}"
                case "${2:-} ${3:-} ${4:-}" in
                    "inspect -f {{.Id}}")
                        id=$(awk -v r="$last" '$1 == r {print $2}' "$FAKE_GC_IMAGES")
                        [ -n "$id" ] || id=$(awk -v r="$last" '$2 == r {print $2; exit}' "$FAKE_GC_IMAGES")
                        if [ -n "$id" ]; then echo "$id"; exit 0; fi
                        echo "Error response from daemon: No such image: $last" >&2
                        exit 1
                        ;;
                    "inspect -f {{len .RepoTags}}")
                        awk -v i="$last" '$2 == i {n++} END {print n + 0}' "$FAKE_GC_IMAGES"
                        exit 0
                        ;;
                    "ls -q --no-trunc")
                        awk -v r="$last" '$1 == r {print $2}' "$FAKE_GC_IMAGES"
                        exit 0
                        ;;
                    "ls --digests --no-trunc")
                        exit 0
                        ;;
                    "ls --no-trunc --format")
                        awk -v r="$last" '{ref=$1; sub(/:[^:\/]*$/, "", ref)} ref == r {print $1, $2}' "$FAKE_GC_IMAGES"
                        exit 0
                        ;;
                esac
                exit 0
            fi
            if [ "${2:-}" = "inspect" ]; then
                echo ""
            fi
            exit 0
            ;;
        create)
            # Extract container for the /opt/agnes-host artifact refresh.
            # Without FAKE_EXTRACT_CID the create fails — simulating "image
            # not pullable and not in the local store", the analogue of the
            # old network-failure simulation for the raw-GitHub fetch.
            if [ -n "${FAKE_EXTRACT_CID:-}" ]; then
                echo "$FAKE_EXTRACT_CID"
                exit 0
            fi
            exit 1
            ;;
        cp)
            # docker cp <cid>:<path-under-/opt/agnes-host/> <dest> — serve
            # the file from the FAKE_HOST_ARTIFACTS_DIR fixture tree. Parse
            # after "agnes-host/" (not a fixed prefix) because the sandbox
            # sed rewrites /opt/agnes* paths wholesale.
            src="${2:-}"
            dest="${3:-}"
            path_in_image="${src#*agnes-host/}"
            if [ -n "${FAKE_HOST_ARTIFACTS_DIR:-}" ] \
               && [ -f "$FAKE_HOST_ARTIFACTS_DIR/$path_in_image" ]; then
                cp "$FAKE_HOST_ARTIFACTS_DIR/$path_in_image" "$dest"
                exit 0
            fi
            exit 1
            ;;
        exec)
            if [ "${3:-} ${4:-}" = "cat /etc/caddy/Caddyfile" ] && [ -n "${FAKE_CADDY_SEEN:-}" ]; then
                cat "$FAKE_CADDY_SEEN"
                exit 0
            fi
            exit 1
            ;;
        rm|pull)
            exit 0
            ;;
        *)
            exit 0
            ;;
    esac
fi
FAKE
    chmod +x "$dir/docker"

    cat > "$dir/curl" <<'FAKE'
#!/usr/bin/env bash
echo "curl $*" >> "$TRANSCRIPT"

url=""
for a in "$@"; do
    case "$a" in
        http*) url="$a" ;;
    esac
done

if [ -n "${WEBHOOK_URL:-}" ] && [ "$url" = "$WEBHOOK_URL" ]; then
    echo "curl-called" >> "$CURL_CALLED"
    exit 0
fi

case "$url" in
    */api/sync/status)
        if [ "${FAKE_SYNC_LOCKED:-0}" = "1" ]; then
            printf '{"locked": true}\n'
        else
            printf '{"locked": false}\n'
        fi
        exit 0
        ;;
    */api/jobs*)
        if [ "${FAKE_DATA_REFRESH_RUNNING:-0}" = "1" ]; then
            printf '{"jobs": [{"id": "job-1", "kind": "data-refresh", "status": "running"}]}\n'
        else
            printf '{"jobs": []}\n'
        fi
        exit 0
        ;;
    *)
        # No other URL is expected: config-file refresh + self-update come
        # from the pinned image via `docker create`/`docker cp`, never from
        # a network fetch (scenarios I/J assert this). Fail loudly so an
        # unexpected fetch shows up as a scenario failure.
        exit 7
        ;;
esac
FAKE
    chmod +x "$dir/curl"

    cat > "$dir/logger" <<'FAKE'
#!/usr/bin/env bash
shift  # -t
shift  # tag
echo "logger: $*" >> "$TRANSCRIPT"
FAKE
    chmod +x "$dir/logger"

    # flock is Linux-only (util-linux); stub it to a no-op so this runs on
    # macOS dev laptops too (same rationale as tests/test_state_applier_host_script.sh).
    cat > "$dir/flock" <<'FAKE'
#!/usr/bin/env bash
exit 0
FAKE
    chmod +x "$dir/flock"
}

# --- Sandbox builder ------------------------------------------------------
# Args: tmp_dir
# Patches the absolute host paths the script hardcodes (`/opt/agnes`, the
# flock lockfile, the shared webhook-config file) onto sandbox-local paths,
# same sed-a-copy technique as tests/test_state_applier_host_script.sh /
# tests/test_db_backup_pg_canary.sh.
sandbox_host_paths() {
    local tmp=$1
    sed \
        -e "s|/opt/agnes|$tmp/opt/agnes|g" \
        -e "s|/usr/local/bin|$tmp/usr-local-bin|g" \
        -e "s|/var/lock/agnes-auto-upgrade.lock|$tmp/agnes-auto-upgrade.lock|g" \
        -e "s|/etc/agnes-watchdog.env|$tmp/nonexistent-agnes-watchdog.env|g" \
        "$2"
}

make_sandboxed_script() {
    local tmp=$1
    mkdir -p "$tmp/opt/agnes"

    # The script sources the shared compose-overlay resolver from
    # /opt/agnes/scripts/ops (delivered by the same artifact refresh) and
    # skips the tick when it is absent, so the sandbox has to provide it or
    # every scenario below exits early without exercising anything.
    mkdir -p "$tmp/opt/agnes/scripts/ops"
    sandbox_host_paths "$tmp" "$(dirname "$script")/agnes-compose-file.sh" > "$tmp/opt/agnes/scripts/ops/agnes-compose-file.sh"

    # Self-update target dir (the sed below relocates /usr/local/bin here);
    # seed it with the current script so `cmp -s` has a real comparand.
    mkdir -p "$tmp/usr-local-bin"
    cp "$script" "$tmp/usr-local-bin/agnes-auto-upgrade.sh"

    local sandboxed=$tmp/agnes-auto-upgrade.sh
    sandbox_host_paths "$tmp" "$script" > "$sandboxed"
    chmod +x "$sandboxed"
    echo "$sandboxed"
}

write_env() {
    # Args: opt_agnes_dir, scheduler_token ("" to omit the key entirely),
    #       apps_subdomain_base ("" / omitted to omit the key entirely)
    local dir=$1 token=$2 apps_base=${3:-}
    {
        echo "AGNES_TAG=test-tag"
        mkdir -p "$dir/state"
        echo "STATE_DIR=$dir/state"
        echo "COMPOSE_FILE=docker-compose.yml:docker-compose.prod.yml:docker-compose.host-mount.yml"
        if [ -n "$token" ]; then
            echo "SCHEDULER_API_TOKEN=$token"
        fi
        if [ -n "$apps_base" ]; then
            echo "APPS_SUBDOMAIN_BASE=$apps_base"
        fi
    } > "$dir/.env"
}

run_scenario() {
    local name=$1
    scenarios_run=$((scenarios_run + 1))
    tmp=$(mktemp -d)
    transcript=$tmp/transcript.log
    curl_called_file=$tmp/curl_called
    readyz_state_dir=$tmp/readyz_state
    mkdir -p "$readyz_state_dir"
    : > "$transcript"
    : > "$curl_called_file"

    sandboxed=$(make_sandboxed_script "$tmp")
    fake_bin=$tmp/bin
    build_fake_bin "$fake_bin"
    write_env "$tmp/opt/agnes" "test-scheduler-token"

    echo "--- scenario $name ---"
}

# =====================================================================
# Scenario A: single-container topology — one-shot recreate unchanged.
# =====================================================================
if scenario_selected A; then
run_scenario A
rc=0
TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    READYZ_STATE_DIR="$readyz_state_dir" \
    FAKE_TOPOLOGY=single \
    WEBHOOK_URL="" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" || rc=$?
[ "$rc" -eq 0 ] || fail "A: script must exit 0 on a healthy single-container recreate (got $rc)"

grep -qF "docker compose ps -q app" "$transcript" \
    || fail "A: drift reference must still be the 'app' service for single-container"
grep -qF "docker compose up -d" "$transcript" \
    || fail "A: expected the one-shot recreate"
grep -qF -- "--no-deps" "$transcript" \
    && fail "A: single-container topology must never use the role-split --no-deps path"
grep -q "curl-called" "$curl_called_file" \
    && fail "A: no alert expected on a healthy run"
echo "OK: A — single-container topology keeps the exact one-shot recreate"
rm -rf "$tmp"
fi

# =====================================================================
# Scenario B: role-split, healthy — worker+gateway first, then api1, api2
# ONE AT A TIME, each readyz-gated. api2 answers 503 twice then 200 (waits
# then proceeds).
# =====================================================================
if scenario_selected B; then
run_scenario B
rc=0
TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    READYZ_STATE_DIR="$readyz_state_dir" \
    FAKE_TOPOLOGY=role_split \
    FAKE_API_REPLICA_LIST=$'api1\napi2' \
    FAKE_HAS_CADDY=1 \
    FAKE_READYZ_FAIL_COUNT_api1=1 \
    FAKE_READYZ_FAIL_COUNT_api2=2 \
    AGNES_AUTO_UPGRADE_READYZ_INTERVAL=1 AGNES_AUTO_UPGRADE_PROXY_TIMEOUT=0 \
    AGNES_AUTO_UPGRADE_READYZ_TIMEOUT=10 \
    WEBHOOK_URL="" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" || rc=$?
[ "$rc" -eq 0 ] || fail "B: script must exit 0 once every replica reports ready (got $rc)"

grep -qF "docker compose ps -q worker" "$transcript" \
    || fail "B: drift reference must be 'worker' under role-split"
l_wg=$(line_num "docker compose up -d --no-deps worker gateway")
l_api1_up=$(line_num "docker compose up -d --no-deps api1")
l_api2_up=$(line_num "docker compose up -d --no-deps api2")
[ -n "$l_wg" ] || fail "B: worker+gateway recreate line missing"
[ -n "$l_api1_up" ] || fail "B: api1 recreate line missing"
[ -n "$l_api2_up" ] || fail "B: api2 recreate line missing"
[ "$l_wg" -lt "$l_api1_up" ] || fail "B: worker+gateway must recreate BEFORE api1"
l_api1_ready=$(grep -n -F -- "docker compose exec -T api1 curl" "$transcript" | tail -1 | cut -d: -f1)
l_api1_first_poll=$(line_num "docker compose exec -T api1 curl")
l_api2_first_poll=$(line_num "docker compose exec -T api2 curl")
[ "$l_api1_up" -lt "$l_api1_first_poll" ] || fail "B: api1's readiness must be polled after its own recreate"
[ "$l_api2_up" -lt "$l_api2_first_poll" ] || fail "B: api2's readiness must be polled after its own recreate"
[ "$(grep -cF "docker compose exec -T api1 curl" "$transcript")" -ge 2 ] || fail "B: api1 should have been polled until ready (503, 200)"
[ "$l_api1_ready" -lt "$l_api2_up" ] || fail "B: api1 must finish (incl. its readyz wait) BEFORE api2 is even touched"
api2_exec_calls=$(grep -cF "docker compose exec -T api2 curl" "$transcript" || true)
[ "$api2_exec_calls" -ge 3 ] || fail "B: api2 should have been polled at least 3x (503, 503, 200) — saw $api2_exec_calls"
l_converge=$(grep -n -E -- "docker compose up -d( --scale [^ ]+)*$" "$transcript" | tail -1 | cut -d: -f1)
l_api2_ready=$(grep -n -F -- "docker compose exec -T api2 curl" "$transcript" | tail -1 | cut -d: -f1)
[ -n "$l_converge" ] || fail "B: the remaining services must be converged with a plain 'docker compose up -d' after the api replicas"
[ "$l_api2_ready" -lt "$l_converge" ] || fail "B: the converging 'docker compose up -d' must run AFTER the last api replica reported ready"
l_caddy=$(grep -n -x -- "docker compose up -d --no-deps caddy" "$transcript" | head -1 | cut -d: -f1)
l_caddy_mtier=$(grep -n -x -- "docker compose up -d --no-deps caddy-mtier" "$transcript" | head -1 | cut -d: -f1)
l_first_converge=$(grep -n -E -- "^docker compose up -d( --scale [^ ]+)*$" "$transcript" | head -1 | cut -d: -f1)
[ -n "$l_caddy" ] && [ -n "$l_caddy_mtier" ] || fail "B: every active proxy must be converged on its own after the replicas, so a changed upstream list does not keep it down for the whole converge"
[ "$l_api2_ready" -lt "$l_caddy" ] && [ "$l_api2_ready" -lt "$l_caddy_mtier" ] && [ "$l_caddy" -lt "$l_first_converge" ] && [ "$l_caddy_mtier" -lt "$l_first_converge" ] || fail "B: the proxies' own converge must run after the last replica is ready and before the first full converge"
grep -q "curl-called" "$curl_called_file" \
    && fail "B: no alert expected when the whole rollout succeeds"
[ -e "$tmp/opt/agnes/.agnes-rollout-pending" ] \
    && fail "B: a completed rollout must clear the unfinished-rollout marker"
echo "OK: B — role-split rolling recreate: worker/gateway then api1/api2 sequentially, waits then proceeds"
rm -rf "$tmp"
fi

# =====================================================================
# Scenario C: role-split, 3 replicas — api2 never reports ready. The
# rollout must ABORT (non-zero exit + alert) WITHOUT ever touching api3.
# =====================================================================
if scenario_selected C; then
run_scenario C
rc=0
TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    READYZ_STATE_DIR="$readyz_state_dir" \
    FAKE_TOPOLOGY=role_split \
    FAKE_API_REPLICA_LIST=$'api1\napi2\napi3' \
    FAKE_READYZ_ALWAYS_FAIL_api2=1 \
    AGNES_AUTO_UPGRADE_READYZ_INTERVAL=1 AGNES_AUTO_UPGRADE_PROXY_TIMEOUT=0 \
    AGNES_AUTO_UPGRADE_READYZ_TIMEOUT=2 \
    WEBHOOK_URL="https://example.invalid/webhook" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" && fail "C: script must exit non-zero when a replica never becomes ready"

grep -qF "docker compose up -d --no-deps api1" "$transcript" \
    || fail "C: api1 must have been recreated"
grep -qF "docker compose up -d --no-deps api2" "$transcript" \
    || fail "C: api2 must have been recreated (and then found unready)"
grep -qF "docker compose up -d --no-deps api3" "$transcript" \
    && fail "C: api3 must NEVER be recreated once api2 aborts the rollout — it must keep serving the previous image"
grep -q "curl-called" "$curl_called_file" \
    || fail "C: a persistent readyz failure must fire the webhook alert"
grep -qF "https://example.invalid/webhook" "$transcript" \
    || fail "C: the alert POST must target WEBHOOK_URL"
grep -q "ABORTED role-split rolling recreate" "$transcript" \
    || fail "C: the abort must be logged"
echo "OK: C — persistent readyz failure aborts the rollout, alerts, and leaves remaining replicas untouched"
rm -rf "$tmp"
fi

if scenario_selected C2; then
run_scenario C2
TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    READYZ_STATE_DIR="$readyz_state_dir" \
    FAKE_TOPOLOGY=role_split \
    FAKE_API_REPLICA_LIST=$'api1\napi2\napi3' \
    FAKE_COMPOSE_UP_RC_api2=1 \
    AGNES_AUTO_UPGRADE_READYZ_INTERVAL=1 AGNES_AUTO_UPGRADE_PROXY_TIMEOUT=0 \
    AGNES_AUTO_UPGRADE_READYZ_TIMEOUT=2 \
    WEBHOOK_URL="https://example.invalid/webhook" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" && fail "C2: script must exit non-zero when an api replica recreate fails"
grep -qF "docker compose exec -T api2 curl" "$transcript" \
    && fail "C2: api2's old container must not be polled after its recreate failed"
grep -qF "docker compose up -d --no-deps api3" "$transcript" \
    && fail "C2: api3 must never be recreated once api2's recreate failed"
grep -q -E -- "docker compose up -d( --scale [^ ]+)*$" "$transcript" \
    && fail "C2: the converging up -d must not run after an aborted rollout"
grep -qx "docker compose up -d --no-deps api2" "$transcript" \
    || fail "C2: the api2 recreate must have been attempted"
grep -q "docker compose up -d --no-deps api2 exited non-zero" "$transcript" \
    || fail "C2: the abort must name the replica whose recreate failed"
[ -e "$tmp/opt/agnes/.agnes-rollout-pending" ] \
    || fail "C2: an aborted rollout must leave the unfinished-rollout marker for the next tick"
grep -q "curl-called" "$curl_called_file" \
    || fail "C2: a failed replica recreate must fire the webhook alert"
: > "$transcript"
TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    READYZ_STATE_DIR="$readyz_state_dir" \
    FAKE_TOPOLOGY=role_split \
    FAKE_API_REPLICA_LIST=$'api1\napi2\napi3' \
    FAKE_TAG_ID=sha256:sameimage000 \
    FAKE_RUNNING_IMAGE_ID=sha256:sameimage000 \
    AGNES_AUTO_UPGRADE_READYZ_INTERVAL=1 AGNES_AUTO_UPGRADE_PROXY_TIMEOUT=0 \
    AGNES_AUTO_UPGRADE_READYZ_TIMEOUT=2 \
    WEBHOOK_URL="" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" || fail "C2: the retry tick must finish the rollout"
l_api3_ready=$(grep -n -F -- "docker compose exec -T api3 curl" "$transcript" | tail -1 | cut -d: -f1)
l_retry_converge=$(grep -n -E -- "^docker compose up -d( --scale [^ ]+)*$" "$transcript" | tail -1 | cut -d: -f1)
[ -n "$l_api3_ready" ] || fail "C2: the next tick must resume the unfinished rollout even with no image or config drift left"
[ -n "$l_retry_converge" ] && [ "$l_api3_ready" -lt "$l_retry_converge" ] \
    || fail "C2: the resumed rollout must converge the remaining services after api3 is ready"
[ -e "$tmp/opt/agnes/.agnes-rollout-pending" ] \
    && fail "C2: the resumed rollout must clear the marker once it completes"
echo "OK: C2 — a failed replica recreate aborts before readiness polling and convergence, and the next tick resumes it"
rm -rf "$tmp"
fi

# =====================================================================
# Scenario D: sync-defer (existing behavior) — /api/sync/status locked.
# =====================================================================
if scenario_selected D; then
run_scenario D
rc=0
TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    READYZ_STATE_DIR="$readyz_state_dir" \
    FAKE_TOPOLOGY=single \
    FAKE_SYNC_LOCKED=1 \
    WEBHOOK_URL="" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" || rc=$?
[ "$rc" -eq 0 ] || fail "D: a deferred tick must still exit 0 (got $rc)"

grep -qF "docker compose up -d" "$transcript" \
    && fail "D: no recreate at all should happen while sync/status reports locked"
grep -q "deferred recreate: sync/refresh in flight (sync/status locked)" "$transcript" \
    || fail "D: the defer reason must name 'sync/status locked'"
echo "OK: D — /api/sync/status locked still defers the recreate entirely"
rm -rf "$tmp"
fi

# =====================================================================
# Scenario E: sync-defer (new behavior) — a running data-refresh job,
# authenticated with SCHEDULER_API_TOKEN.
# =====================================================================
if scenario_selected E; then
run_scenario E
rc=0
TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    READYZ_STATE_DIR="$readyz_state_dir" \
    FAKE_TOPOLOGY=single \
    FAKE_SYNC_LOCKED=0 \
    FAKE_DATA_REFRESH_RUNNING=1 \
    WEBHOOK_URL="" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" || rc=$?
[ "$rc" -eq 0 ] || fail "E: a deferred tick must still exit 0 (got $rc)"

grep -qF "docker compose up -d" "$transcript" \
    && fail "E: no recreate should happen while a data-refresh job is running"
grep -qF "/api/jobs?kind=data-refresh&status=running" "$transcript" \
    || fail "E: the jobs endpoint must be queried with kind=data-refresh&status=running"
grep -qF "Authorization: Bearer test-scheduler-token" "$transcript" \
    || fail "E: the jobs query must authenticate with the SCHEDULER_API_TOKEN bearer"
grep -q "deferred recreate: sync/refresh in flight (data-refresh job running)" "$transcript" \
    || fail "E: the defer reason must name 'data-refresh job running'"
echo "OK: E — a running data-refresh job defers the recreate, authenticated via SCHEDULER_API_TOKEN"
rm -rf "$tmp"
fi

# =====================================================================
# Scenario F: fail-open — no SCHEDULER_API_TOKEN configured. The jobs
# probe must never even be attempted, and (with no other busy signal)
# the recreate proceeds normally.
# =====================================================================
if scenario_selected F; then
tmp=$(mktemp -d)
transcript=$tmp/transcript.log
curl_called_file=$tmp/curl_called
readyz_state_dir=$tmp/readyz_state
mkdir -p "$readyz_state_dir"
: > "$transcript"
: > "$curl_called_file"
sandboxed=$(make_sandboxed_script "$tmp")
fake_bin=$tmp/bin
build_fake_bin "$fake_bin"
write_env "$tmp/opt/agnes" ""   # no SCHEDULER_API_TOKEN key at all
echo "--- scenario F ---"

rc=0
TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    READYZ_STATE_DIR="$readyz_state_dir" \
    FAKE_TOPOLOGY=single \
    FAKE_SYNC_LOCKED=0 \
    FAKE_DATA_REFRESH_RUNNING=1 \
    WEBHOOK_URL="" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" || rc=$?
[ "$rc" -eq 0 ] || fail "F: recreate should proceed when there is no other busy signal (got $rc)"

grep -qF "/api/jobs" "$transcript" \
    && fail "F: the jobs probe must never be attempted without a SCHEDULER_API_TOKEN"
grep -qF "docker compose up -d" "$transcript" \
    || fail "F: the recreate must proceed when the token is absent and no other signal is busy"
echo "OK: F — missing SCHEDULER_API_TOKEN skips the jobs probe (fails open) and the recreate proceeds"
rm -rf "$tmp"
fi

# =====================================================================
# Scenario G: role-split, worker+gateway recreate itself hard-fails. The
# rollout must ABORT (non-zero exit + alert) WITHOUT ever recreating any
# api replica — a failed worker/gateway recreate must not be papered over
# by rolling the api replicas forward anyway.
# =====================================================================
if scenario_selected G; then
run_scenario G
rc=0
TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    READYZ_STATE_DIR="$readyz_state_dir" \
    FAKE_TOPOLOGY=role_split \
    FAKE_API_REPLICA_LIST=$'api1\napi2' \
    FAKE_COMPOSE_UP_RC=1 \
    AGNES_AUTO_UPGRADE_READYZ_INTERVAL=1 AGNES_AUTO_UPGRADE_PROXY_TIMEOUT=0 \
    AGNES_AUTO_UPGRADE_READYZ_TIMEOUT=2 \
    WEBHOOK_URL="https://example.invalid/webhook" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" && fail "G: script must exit non-zero when the worker/gateway recreate itself fails"

grep -qF "docker compose up -d --no-deps worker gateway" "$transcript" \
    || fail "G: the worker/gateway recreate must have been attempted"
grep -qF "docker compose up -d --no-deps api1" "$transcript" \
    && fail "G: api1 must NEVER be recreated when worker/gateway recreate hard-fails"
grep -qF "docker compose up -d --no-deps api2" "$transcript" \
    && fail "G: api2 must NEVER be recreated when worker/gateway recreate hard-fails"
grep -qF "docker compose exec -T api1 curl" "$transcript" \
    && fail "G: api1 readyz must never be polled — it was never touched"
grep -q "curl-called" "$curl_called_file" \
    || fail "G: a hard-failed worker/gateway recreate must fire the webhook alert"
grep -qF "https://example.invalid/webhook" "$transcript" \
    || fail "G: the alert POST must target WEBHOOK_URL"
grep -q "ABORTED role-split rolling recreate — worker/gateway recreate failed" "$transcript" \
    || fail "G: the abort must be logged with the worker/gateway-specific reason"
echo "OK: G — worker/gateway recreate failure aborts the rollout, alerts, and never touches api replicas"
rm -rf "$tmp"
fi

# =====================================================================
# Scenario H: docker GC on a NO-DRIFT tick. The prune used to be the last
# statement inside the drift block, so a VM only ever reclaimed disk on a
# tick that happened to recreate containers — and never at all on a box
# sitting on the current image. Both prunes must now run on every tick,
# BEFORE the pull (so a nearly-full boot disk has room for the new image),
# without recreating anything.
# =====================================================================
if scenario_selected H; then
run_scenario H
rc=0
TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    READYZ_STATE_DIR="$readyz_state_dir" \
    FAKE_TOPOLOGY=single \
    FAKE_TAG_ID=sha256:sameimage000 \
    FAKE_RUNNING_IMAGE_ID=sha256:sameimage000 \
    WEBHOOK_URL="" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" || rc=$?
[ "$rc" -eq 0 ] || fail "H: a no-drift tick must exit 0 (got $rc)"

grep -qF "docker compose up -d" "$transcript" \
    && fail "H: nothing may be recreated when the running image already matches the tag"
grep -qF "docker image prune -f" "$transcript" \
    || fail "H: dangling images must be pruned even when no upgrade happened"
grep -qF "docker builder prune" "$transcript" \
    || fail "H: the BuildKit cache must be pruned even when no upgrade happened"
l_img_prune=$(line_num "docker image prune -f")
l_bld_prune=$(line_num "docker builder prune")
l_pull=$(line_num "docker compose pull")
[ -n "$l_pull" ] || fail "H: the pull line is missing from the transcript"
[ "$l_img_prune" -lt "$l_pull" ] \
    || fail "H: image prune must run BEFORE the pull, so a full boot disk gets room first"
[ "$l_bld_prune" -lt "$l_pull" ] \
    || fail "H: builder prune must run BEFORE the pull, so a full boot disk gets room first"
grep -qF -- "--filter until=" "$transcript" \
    || fail "H: builder prune must keep a retention window rather than dropping the whole cache"
grep -qE "docker image prune( -f)? -a| --all" "$transcript" \
    && fail "H: image prune must stay dangling-only — -a would drop tagged images a data app still needs"
echo "OK: H — both prunes run on a no-drift tick, before the pull, dangling-only"
rm -rf "$tmp"
fi

# =====================================================================
# Scenario I: host-artifact refresh from the pinned image. The config
# files and the script's self-update must come from /opt/agnes-host/ in
# the image (docker create + docker cp), never from a network fetch of
# the source repo — and an extracted config change ALONE (image ids
# equal) must count as drift and trigger the recreate.
# =====================================================================
if scenario_selected I; then
run_scenario I

# Fixture "image": /opt/agnes-host/ artifact tree the fake docker cp
# serves from.
host_artifacts=$tmp/host-artifacts
mkdir -p "$host_artifacts/scripts/ops" "$host_artifacts/static"
printf '# compose fresh-from-image\n' > "$host_artifacts/docker-compose.yml"
printf '# caddyfile fresh-from-image\n' > "$host_artifacts/Caddyfile"
cp "$(dirname "$script")/agnes-compose-file.sh" "$host_artifacts/scripts/ops/agnes-compose-file.sh"
printf '#!/bin/bash\n# self-update fresh-from-image\n' > "$host_artifacts/agnes-auto-upgrade.sh"

# Stale on-disk state the extraction must overwrite, plus a config marker
# that disagrees with whatever hash the refreshed tree produces — so the
# recreate below rides on CONFIG drift alone (image ids are forced equal).
printf '# compose stale-on-disk\n' > "$tmp/opt/agnes/docker-compose.yml"
printf 'bogus-marker-hash\n' > "$tmp/opt/agnes/.agnes-config-applied"

rc=0
TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    READYZ_STATE_DIR="$readyz_state_dir" \
    FAKE_TOPOLOGY=single \
    FAKE_TAG_ID=sha256:sameimage000 \
    FAKE_RUNNING_IMAGE_ID=sha256:sameimage000 \
    FAKE_EXTRACT_CID=extractcid123 \
    FAKE_HOST_ARTIFACTS_DIR="$host_artifacts" \
    WEBHOOK_URL="" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" || rc=$?
[ "$rc" -eq 0 ] || fail "I: a healthy artifact-refresh tick must exit 0 (got $rc)"

grep -qF "docker create" "$transcript" \
    || fail "I: the refresh must create an extract container from the pinned image"
grep -q "raw.githubusercontent.com" "$transcript" \
    && fail "I: no network fetch of the source repo may remain — artifacts come from the image"
grep -qF "curl -fsSL" "$transcript" \
    && fail "I: the old curl-based artifact/self-update fetch must be gone entirely"
grep -qF "# compose fresh-from-image" "$tmp/opt/agnes/docker-compose.yml" \
    || fail "I: docker-compose.yml must be refreshed from the image's /opt/agnes-host/"
grep -qF "# caddyfile fresh-from-image" "$tmp/opt/agnes/Caddyfile" \
    || fail "I: Caddyfile must be extracted from the image too"
grep -qF "docker compose up -d" "$transcript" \
    || fail "I: an extracted config change alone (equal image ids) must trigger the recreate"
grep -qF "bogus-marker-hash" "$tmp/opt/agnes/.agnes-config-applied" \
    && fail "I: the config marker must be rewritten after the recreate"
grep -qF "# self-update fresh-from-image" "$tmp/usr-local-bin/agnes-auto-upgrade.sh" \
    || fail "I: the self-update must install the script shipped in the image"
grep -q "self-update: replaced" "$transcript" \
    || fail "I: the self-update replacement must be logged"
expected_hash=$(bash -c '. "$1" && agnes_config_hash "$2"' _ "$host_artifacts/scripts/ops/agnes-compose-file.sh" "$host_artifacts")
[ "$(cat "$tmp/opt/agnes/state/config-hash" 2>/dev/null)" = "$expected_hash" ] \
    || fail "I: the published config-hash must equal the hash of the image's /opt/agnes-host release files"
echo "OK: I — config files + self-update extract from the pinned image, config drift alone recreates, config hash published"
rm -rf "$tmp"
fi

# =====================================================================
# Scenario J: the extract container cannot be created at all (image not
# pullable and absent from the local store). The tick must degrade to
# WARN-and-keep-existing: no config file touched, no recreate (image ids
# equal, marker lazily initialized), exit 0 — and still no network fetch.
# =====================================================================
if scenario_selected J; then
run_scenario J
printf '# compose pre-existing\n' > "$tmp/opt/agnes/docker-compose.yml"

rc=0
TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    READYZ_STATE_DIR="$readyz_state_dir" \
    FAKE_TOPOLOGY=single \
    FAKE_TAG_ID=sha256:sameimage000 \
    FAKE_RUNNING_IMAGE_ID=sha256:sameimage000 \
    WEBHOOK_URL="" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" || rc=$?
[ "$rc" -eq 0 ] || fail "J: a tick without an extract container must still exit 0 (got $rc)"

grep -qF "# compose pre-existing" "$tmp/opt/agnes/docker-compose.yml" \
    || fail "J: existing config files must be kept untouched when extraction is unavailable"
grep -q "cannot create an extract container" "$transcript" \
    || fail "J: the unavailable extract container must be WARN-logged"
grep -qF "docker compose up -d" "$transcript" \
    && fail "J: nothing may be recreated on a no-drift tick without an extract container"
grep -q "raw.githubusercontent.com" "$transcript" \
    && fail "J: extraction failure must NOT fall back to a network fetch of the source repo"
echo "OK: J — no extract container degrades to WARN-and-keep-existing, no recreate, no network fetch"
rm -rf "$tmp"
fi

# =====================================================================
# Scenario K: APPS_SUBDOMAIN_BASE configured. Two things must hold, and
# the first is why this scenario exists at all:
#
#   1. The tick must COMPLETE. Every scenario above leaves
#      APPS_SUBDOMAIN_BASE unset, so the data-app-subdomain block is
#      skipped entirely and a bug inside it is invisible. A revision of
#      this script deleted the RAW_BASE definition but left `$RAW_BASE`
#      referenced in that block; under `set -u` the expansion aborted the
#      tick — on every VM with a subdomain base — before the recreate and
#      before the self-update, which is the one mechanism that could have
#      delivered a fix. Asserting exit 0 with the base set is the guard.
#   2. The vhost fragment must come from the pinned image's
#      /opt/agnes-host/, exactly like every other host artifact — not
#      from an unauthenticated fetch of the source repo's main branch,
#      which is the pin this whole change exists to restore.
# =====================================================================
if scenario_selected K; then
run_scenario K
write_env "$tmp/opt/agnes" "test-scheduler-token" "apps.example.com"

host_artifacts=$tmp/host-artifacts
mkdir -p "$host_artifacts/scripts/ops" "$host_artifacts/static"
printf '# compose fresh-from-image\n' > "$host_artifacts/docker-compose.yml"
printf '# caddyfile fresh-from-image\n' > "$host_artifacts/Caddyfile"
printf '# apps-subdomain fragment fresh-from-image\n' > "$host_artifacts/Caddyfile.apps-subdomain"
cp "$(dirname "$script")/agnes-compose-file.sh" "$host_artifacts/scripts/ops/agnes-compose-file.sh"
printf '#!/bin/bash\n# self-update fresh-from-image\n' > "$host_artifacts/agnes-auto-upgrade.sh"

# A stale fragment on disk — the extraction must overwrite it.
printf '# apps-subdomain fragment stale-on-disk\n' > "$tmp/opt/agnes/Caddyfile.apps-subdomain"

rc=0
TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    READYZ_STATE_DIR="$readyz_state_dir" \
    FAKE_TOPOLOGY=single \
    FAKE_TAG_ID=sha256:sameimage000 \
    FAKE_RUNNING_IMAGE_ID=sha256:sameimage000 \
    FAKE_EXTRACT_CID=extractcid123 \
    FAKE_HOST_ARTIFACTS_DIR="$host_artifacts" \
    WEBHOOK_URL="" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" || rc=$?
[ "$rc" -eq 0 ] || fail "K: a tick with APPS_SUBDOMAIN_BASE set must complete (got $rc) — an unbound variable under 'set -u' aborts before the recreate AND the self-update"

grep -qF "agnes-host/Caddyfile.apps-subdomain" "$transcript" \
    || fail "K: the vhost fragment must be extracted from the image's /opt/agnes-host/"
grep -qF "# apps-subdomain fragment fresh-from-image" "$tmp/opt/agnes/Caddyfile.apps-subdomain" \
    || fail "K: the on-disk fragment must be replaced by the one shipped in the pinned image"
grep -qF "curl -fsSL" "$transcript" \
    && fail "K: the fragment must not be fetched over the network — no raw-main fetch may survive"
grep -q "raw.githubusercontent.com" "$transcript" \
    && fail "K: no fetch of the source repo's main branch may remain"
grep -qF "on_demand_tls" "$tmp/opt/agnes/Caddyfile" \
    || fail "K: the on-demand-TLS global options block must be prepended to the Caddyfile"
grep -qF "# apps-subdomain fragment fresh-from-image" "$tmp/opt/agnes/Caddyfile" \
    || fail "K: the image's fragment must be the one appended to the Caddyfile"
grep -qF "# self-update fresh-from-image" "$tmp/usr-local-bin/agnes-auto-upgrade.sh" \
    || fail "K: the self-update must still run on a VM with a data-app subdomain base"
echo "OK: K — APPS_SUBDOMAIN_BASE set: tick completes, fragment comes from the image, Caddyfile wired, self-update runs"
rm -rf "$tmp"
fi

# =====================================================================
# Scenario L: APPS_SUBDOMAIN_BASE set, but no extract container (the
# scenario-J failure mode). The fragment refresh must degrade exactly
# like every other host artifact — WARN, keep the existing copy, still
# wire the Caddyfile from it — rather than aborting the tick or reaching
# for the network.
# =====================================================================
if scenario_selected L; then
run_scenario L
write_env "$tmp/opt/agnes" "test-scheduler-token" "apps.example.com"
printf '# caddyfile pre-existing\n' > "$tmp/opt/agnes/Caddyfile"
printf '# apps-subdomain fragment pre-existing\n' > "$tmp/opt/agnes/Caddyfile.apps-subdomain"

rc=0
TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    READYZ_STATE_DIR="$readyz_state_dir" \
    FAKE_TOPOLOGY=single \
    FAKE_TAG_ID=sha256:sameimage000 \
    FAKE_RUNNING_IMAGE_ID=sha256:sameimage000 \
    WEBHOOK_URL="" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" || rc=$?
[ "$rc" -eq 0 ] || fail "L: a tick with APPS_SUBDOMAIN_BASE set and no extract container must still exit 0 (got $rc)"

grep -qF "# apps-subdomain fragment pre-existing" "$tmp/opt/agnes/Caddyfile.apps-subdomain" \
    || fail "L: the existing fragment must be kept untouched when extraction is unavailable"
grep -qF "curl -fsSL" "$transcript" \
    && fail "L: an unavailable extract container must NOT fall back to a network fetch of the fragment"
grep -q "raw.githubusercontent.com" "$transcript" \
    && fail "L: no fetch of the source repo's main branch may remain"
grep -qF "on_demand_tls" "$tmp/opt/agnes/Caddyfile" \
    || fail "L: the Caddyfile must still be wired from the fragment already on disk"
grep -qF "# apps-subdomain fragment pre-existing" "$tmp/opt/agnes/Caddyfile" \
    || fail "L: the on-disk fragment must be the one appended to the Caddyfile"
echo "OK: L — no extract container with a subdomain base: WARN-and-keep-existing, tick completes, no network fetch"
rm -rf "$tmp"
fi

# =====================================================================
# Scenario M: AGNES_UPGRADE_MAX_DEFER_SECONDS=0 — the defer guard is off,
# so a locked sync no longer holds the upgrade back at all. This is the
# dev-instance setting: an interrupted refresh is re-run by the scheduler,
# while a deploy that waits on it is what actually costs time.
# =====================================================================
if scenario_selected M; then
run_scenario M
echo "AGNES_UPGRADE_MAX_DEFER_SECONDS=0" >> "$tmp/opt/agnes/.env"
rc=0
TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    READYZ_STATE_DIR="$readyz_state_dir" \
    FAKE_TOPOLOGY=single \
    FAKE_SYNC_LOCKED=1 \
    WEBHOOK_URL="" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" || rc=$?
[ "$rc" -eq 0 ] || fail "M: the tick must exit 0 (got $rc)"

grep -qF "docker compose up -d" "$transcript" \
    || fail "M: the recreate must proceed despite sync/status being locked when the cap is 0"
grep -q "defer disabled (AGNES_UPGRADE_MAX_DEFER_SECONDS=0)" "$transcript" \
    || fail "M: the override must be logged, so an operator can see why a sync was interrupted"
[ -f "$tmp/opt/agnes/.agnes-upgrade-deferred-since" ] \
    && fail "M: nothing was deferred, so no defer marker may be written"
echo "OK: M — AGNES_UPGRADE_MAX_DEFER_SECONDS=0 recreates despite a locked sync"
rm -rf "$tmp"
fi

# =====================================================================
# Scenario N: a positive cap defers the FIRST tick (recording when the
# wait started) and recreates once the pending drift has waited longer
# than the cap — the starvation bound. Default (unset) behavior is
# scenario D above, which must stay an unbounded defer.
# =====================================================================
if scenario_selected N; then
run_scenario N
echo "AGNES_UPGRADE_MAX_DEFER_SECONDS=600" >> "$tmp/opt/agnes/.env"
marker=$tmp/opt/agnes/.agnes-upgrade-deferred-since

rc=0
TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    READYZ_STATE_DIR="$readyz_state_dir" \
    FAKE_TOPOLOGY=single \
    FAKE_SYNC_LOCKED=1 \
    WEBHOOK_URL="" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" || rc=$?
[ "$rc" -eq 0 ] || fail "N: the first (deferred) tick must exit 0 (got $rc)"
grep -qF "docker compose up -d" "$transcript" \
    && fail "N: the first tick is still inside the cap and must defer"
[ -f "$marker" ] \
    || fail "N: the first deferred tick must record when the wait started"

# Back-date the marker past the cap: the same pending drift has now been
# held back longer than the operator allows.
printf '%s\n' "$(( $(date +%s) - 601 ))" > "$marker"
: > "$transcript"
rc=0
TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    READYZ_STATE_DIR="$readyz_state_dir" \
    FAKE_TOPOLOGY=single \
    FAKE_SYNC_LOCKED=1 \
    WEBHOOK_URL="" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" || rc=$?
[ "$rc" -eq 0 ] || fail "N: the capped tick must exit 0 (got $rc)"
grep -qF "docker compose up -d" "$transcript" \
    || fail "N: once the cap is exceeded the recreate must proceed despite the locked sync"
grep -q "defer cap reached after" "$transcript" \
    || fail "N: the cap breach must be logged with how long the upgrade waited"
[ -f "$marker" ] \
    && fail "N: a successful recreate must clear the marker so the next defer starts its own clock"
echo "OK: N — a positive cap defers first, then recreates once the pending drift outlives it"
rm -rf "$tmp"
fi

# =====================================================================
# Scenario O: a tick with NO drift must clear a leftover defer marker.
# The marker times ONE pending drift. If that drift disappears — a
# stable tag rolled back onto the running image, a config file reverted
# — a marker left behind would be inherited by the next, unrelated
# drift, which could then blow through the cap on its very first tick
# and interrupt a sync it should have deferred. Only a successful
# recreate used to clear it; a vanished drift must too.
# =====================================================================
if scenario_selected O; then
run_scenario O
echo "AGNES_UPGRADE_MAX_DEFER_SECONDS=600" >> "$tmp/opt/agnes/.env"
marker=$tmp/opt/agnes/.agnes-upgrade-deferred-since

# Tick 1: drift present, nothing busy — recreate, which records the
# applied config hash so the next tick can see "no config drift".
rc=0
TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    READYZ_STATE_DIR="$readyz_state_dir" \
    FAKE_TOPOLOGY=single \
    WEBHOOK_URL="" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" || rc=$?
[ "$rc" -eq 0 ] || fail "O: the priming recreate must exit 0 (got $rc)"
grep -qF "docker compose up -d" "$transcript" \
    || fail "O: the priming tick must actually recreate so the config hash is recorded"

# A deferral clock left over from a drift that has since gone away.
printf '%s\n' "$(( $(date +%s) - 601 ))" > "$marker"
: > "$transcript"

# Tick 2: image ids equal and config unchanged since tick 1 — no drift.
rc=0
TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    READYZ_STATE_DIR="$readyz_state_dir" \
    FAKE_TOPOLOGY=single \
    FAKE_TAG_ID=sha256:sameimage000 \
    FAKE_RUNNING_IMAGE_ID=sha256:sameimage000 \
    WEBHOOK_URL="" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" || rc=$?
[ "$rc" -eq 0 ] || fail "O: a no-drift tick must exit 0 (got $rc)"
grep -qF "docker compose up -d" "$transcript" \
    && fail "O: there is no drift on this tick, so nothing may be recreated"
[ -f "$marker" ] \
    && fail "O: a tick with no drift must clear the stale defer marker, or the next drift inherits this wait"
echo "OK: O — a vanished drift clears the deferral clock, not just a successful recreate"
rm -rf "$tmp"
fi

if scenario_selected P; then
run_scenario P
app=ghcr.io/keboola/agnes-the-ai-analyst
dispatcher=europe-west1-docker.pkg.dev/example/agnes-sidecars/dispatcher
{
    echo "DISPATCHER_IMAGE=$dispatcher:new"
    echo "AGNES_EXTRACTION_WORKER_IMAGE=$app:worker-pin"
    echo "AGNES_DATA_APPS_RUNTIME_IMAGE=example/data-app-runtime:1"
} >> "$tmp/opt/agnes/.env"
gc_images=$tmp/gc-images
cat > "$gc_images" <<EOF
$app:test-tag sha256:appcurrent
$app:stable-old sha256:appstale
$app:prev-running sha256:apprunning
$app:worker-pin sha256:workerpin
$app:alias-a sha256:multitag
$app:alias-b sha256:multitag
$dispatcher:new sha256:dispatchernew
$dispatcher:old sha256:dispatcherold
example/data-app-runtime:1 sha256:runtime
example/data-app-runtime:0 sha256:runtimeold
EOF
rc=0
TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    READYZ_STATE_DIR="$readyz_state_dir" \
    FAKE_TOPOLOGY=single \
    FAKE_GC_IMAGES="$gc_images" \
    FAKE_GC_IN_USE="sha256:apprunning sha256:dispatchernew" \
    WEBHOOK_URL="" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" || rc=$?
[ "$rc" -eq 0 ] || fail "P: the tick must exit 0 (got $rc)"
grep -qxF "docker image rm sha256:appstale" "$transcript" \
    || fail "P: the unused previous app tag must be removed"
grep -qxF "docker image rm sha256:dispatcherold" "$transcript" \
    || fail "P: the unused previous dispatcher tag must be removed"
for kept in appcurrent apprunning workerpin multitag dispatchernew runtime runtimeold; do
    grep -qF "docker image rm sha256:$kept" "$transcript" \
        && fail "P: sha256:$kept must never be removed"
done
[ "$(grep -c '^docker image rm ' "$transcript")" -eq 2 ] \
    || fail "P: exactly the two superseded images may be removed"
grep -qF "removed superseded image $app:stable-old" "$transcript" \
    || fail "P: each removal must be logged with the tag it had"
echo "OK: P — only unused, unconfigured single-tag images of the collected repositories are removed"
rm -rf "$tmp"
fi

if scenario_selected Q; then
run_scenario Q
echo "DISPATCHER_IMAGE=europe-west1-docker.pkg.dev/example/agnes-sidecars/dispatcher:new" >> "$tmp/opt/agnes/.env"
gc_images=$tmp/gc-images
cat > "$gc_images" <<EOF
ghcr.io/keboola/agnes-the-ai-analyst:test-tag sha256:appcurrent
ghcr.io/keboola/agnes-the-ai-analyst:stable-old sha256:appstale
EOF
rc=0
TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    READYZ_STATE_DIR="$readyz_state_dir" \
    FAKE_TOPOLOGY=single \
    FAKE_GC_IMAGES="$gc_images" \
    FAKE_GC_PS_FAIL=1 \
    WEBHOOK_URL="" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" || rc=$?
[ "$rc" -eq 0 ] || fail "Q: a failed inventory must not abort the tick (got $rc)"
grep -qF "docker image rm" "$transcript" \
    && fail "Q: without a container inventory nothing may be removed"
grep -qF "docker compose up -d" "$transcript" \
    || fail "Q: the upgrade must still proceed"
echo "OK: Q — a failed container inventory removes nothing and the upgrade proceeds"
rm -rf "$tmp"
fi

run_caddy_scenario() {
    local name=$1
    run_scenario "$name"
    printf '{\n}\n# caddyfile current\n' > "$tmp/opt/agnes/Caddyfile"
    printf '%s' "$2" > "$tmp/caddy-seen"
    rc=0
    TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
        READYZ_STATE_DIR="$readyz_state_dir" \
        FAKE_TOPOLOGY=single \
        FAKE_TAG_ID=sha256:sameimage000 \
        FAKE_RUNNING_IMAGE_ID=sha256:sameimage000 \
        FAKE_CADDY_SEEN="$tmp/caddy-seen" \
        WEBHOOK_URL="" \
        PATH="$fake_bin:$PATH" \
        bash "$sandboxed" || rc=$?
    [ "$rc" -eq 0 ] || fail "$name: the tick must exit 0 (got $rc)"
}

if scenario_selected R; then
run_caddy_scenario R $'# caddyfile the running container still sees\n'
grep -qxF "docker compose up -d --no-deps --force-recreate caddy" "$transcript" \
    || fail "R: a caddy serving a Caddyfile that differs from the host file must be recreated"
grep -qF "recreated caddy to load the current Caddyfile" "$transcript" \
    || fail "R: the caddy recreate must be logged"
[ "$(grep -c '^docker compose up -d' "$transcript")" -eq 1 ] \
    || fail "R: caddy is the only thing recreated when neither the image nor the config drifted"
echo "OK: R — a caddy serving a stale Caddyfile is recreated, nothing else is"
rm -rf "$tmp"
fi

if scenario_selected S; then
run_caddy_scenario S $'{\n}\n# caddyfile current\n'
grep -qF -- "--force-recreate caddy" "$transcript" \
    && fail "S: a caddy already serving the host Caddyfile must be left alone"
echo "OK: S — a caddy serving the host Caddyfile is left alone"
rm -rf "$tmp"
fi


if scenario_selected T; then
run_scenario T
rc=0
TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    READYZ_STATE_DIR="$readyz_state_dir" \
    FAKE_TOPOLOGY=role_split \
    FAKE_API_REPLICA_LIST=api \
    FAKE_TAG_ID=sha256:sameimage000 \
    FAKE_RUNNING_IMAGE_ID=sha256:sameimage000 \
    WEBHOOK_URL="" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" || rc=$?
[ "$rc" -eq 0 ] || fail "T: a no-drift tick must exit 0 (got $rc)"
grep -qF "docker compose ps -q worker" "$transcript" \
    || fail "T: without an app service the drift reference must be 'worker'"
grep -qF "docker compose ps -q app" "$transcript" \
    && fail "T: an app service the compose config does not define must not be the drift reference"
grep -qF "docker compose up -d" "$transcript" \
    && fail "T: nothing may be recreated when the worker already runs the tagged image"
echo "OK: T — a role split with one api service and no app compares the worker, so a quiet tick stays quiet"
rm -rf "$tmp"
fi

run_one_api_tick() {
    rc=0
    : > "$transcript"
    TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
        READYZ_STATE_DIR="$readyz_state_dir" \
        FAKE_TOPOLOGY=role_split \
        FAKE_API_REPLICA_LIST=api \
        FAKE_CID_PER_SERVICE=1 \
        FAKE_TAG_ID=sha256:sameimage000 \
        FAKE_IMAGE_worker=sha256:sameimage000 \
        FAKE_IMAGE_gateway=sha256:sameimage000 \
        WEBHOOK_URL="" \
        PATH="$fake_bin:$PATH" \
        "$@" bash "$sandboxed" || rc=$?
}

if scenario_selected U; then
run_scenario U
run_one_api_tick env FAKE_IMAGE_api=sha256:oldimage000
[ "$rc" -eq 0 ] || fail "U1: the tick must exit 0 (got $rc)"
grep -qF "docker compose ps -q api" "$transcript" \
    || fail "U1: without an app service the api must be compared too"
grep -qF "docker compose up -d" "$transcript" \
    || fail "U1: an api left on the old image after a partial upgrade must be recreated"

run_one_api_tick env FAKE_IMAGE_api=sha256:sameimage000 FAKE_STOPPED_api=1
grep -qF "docker compose up -d" "$transcript" \
    || fail "U2: a stopped api must be started even when the worker runs the tagged image"

run_one_api_tick env FAKE_IMAGE_api=sha256:sameimage000
grep -qF "docker compose up -d" "$transcript" \
    && fail "U3: nothing may be recreated when every app-image service runs the tagged image"
echo "OK: U — without an app service every app-image service is compared, so a stale or stopped api is repaired"
rm -rf "$tmp"
fi

if scenario_selected P2; then
run_scenario P
run_premigrate_tick() {
    rc=0
    : > "$transcript"
    : > "$curl_called_file"
    TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
        READYZ_STATE_DIR="$readyz_state_dir" \
        FAKE_TOPOLOGY=single \
        FAKE_HAS_MIGRATE=1 \
        WEBHOOK_URL="http://hook.invalid/x" \
        PATH="$fake_bin:$PATH" \
        "$@" bash "$sandboxed" || rc=$?
}
marker="$tmp/opt/agnes/.agnes-premigrate-failed"

run_premigrate_tick env FAKE_MIGRATE_RC=1
[ "$rc" -ne 0 ] || fail "P1: a failed pre-migration must end the tick non-zero"
grep -qF "docker compose run --rm --no-deps -T migrate" "$transcript" \
    || fail "P1: the new image must be pre-migrated in a one-off migrate container"
grep -qF "docker compose up -d --no-recreate --wait postgres" "$transcript" \
    || fail "P1: Postgres must be brought up without recreating it before the pre-migration"
grep -E "^docker compose up -d( |$)" "$transcript" | grep -vF -- "--no-recreate --wait postgres" | grep -q . \
    && fail "P1: a failed pre-migration must not recreate any container"
grep -q "curl-called" "$curl_called_file" \
    || fail "P1: a failed pre-migration must alert"
[ "$(cat "$marker" 2>/dev/null)" = "sha256:newimage000" ] \
    || fail "P1: the failed image id must be recorded"
grep -q "migration-output-marker" "$transcript" \
    && fail "P1: the migration output must stay out of the tick log and the alert"
[ -f "$tmp/opt/agnes/.agnes-premigrate-failed.log" ] \
    || fail "P1: the migration output must be kept on the VM"

run_premigrate_tick env FAKE_MIGRATE_RC=0
grep -qF "docker compose run" "$transcript" \
    && fail "P2: the image whose pre-migration failed must not be retried"
grep -qF "docker compose up -d" "$transcript" \
    && fail "P2: the stack stays on the previous image while the failed image is held"
grep -q "curl-called" "$curl_called_file" \
    && fail "P2: a held image must not alert again"

run_premigrate_tick env FAKE_MIGRATE_RC=0 FAKE_TAG_ID=sha256:fixedimage000
grep -qF "docker compose run --rm --no-deps -T migrate" "$transcript" \
    || fail "P3: a new image must be pre-migrated again"
grep -qF "docker compose up -d" "$transcript" \
    || fail "P3: a successful pre-migration must go on to the recreate"
[ -e "$marker" ] && fail "P3: a successful pre-migration must clear the failure marker"
echo "OK: P — a failed pre-migration holds the running stack, alerts once, and a new image retries"
rm -rf "$tmp"
fi

if scenario_selected provider; then
for provider_case in absolute-state-symlink retired default pin-retired malformed unreadable unsupported invalid-shape invalid-type missing-yaml runtime-unavailable; do
    run_scenario "provider-$provider_case"
    provider_error=""
    case "$provider_case" in
        absolute-state-symlink)
            printf 'chat: {}\n' > "$tmp/opt/agnes/state/config.yaml"
            ln -s "$tmp/opt/agnes/state/config.yaml" "$tmp/opt/agnes/state/instance.yaml"
            ;;
        retired) printf 'chat:\n  provider: " kai-agent "\n' > "$tmp/opt/agnes/state/instance.yaml"; provider_error=unsupported ;;
        missing-yaml|runtime-unavailable) printf 'chat: {}\n' > "$tmp/opt/agnes/state/instance.yaml" ;;
        default) printf 'chat: {}\n' > "$tmp/opt/agnes/state/instance.yaml" ;;
        pin-retired)
            printf 'AGNES_CHAT_PROVIDER=" kai-agent "\n' >> "$tmp/opt/agnes/.env"
            printf 'chat:\n  provider: docker\n' > "$tmp/opt/agnes/state/instance.yaml"
            provider_error=unsupported
            ;;
        malformed) printf 'chat: [secret-sentinel\n' > "$tmp/opt/agnes/state/instance.yaml"; provider_error=invalid ;;
        unreadable) mkdir "$tmp/opt/agnes/state/instance.yaml"; provider_error=unreadable ;;
        unsupported) printf 'chat:\n  provider: secret-sentinel\n' > "$tmp/opt/agnes/state/instance.yaml"; provider_error=unsupported ;;
        invalid-shape) printf 'chat: [secret-sentinel]\n' > "$tmp/opt/agnes/state/instance.yaml"; provider_error=invalid ;;
        invalid-type) printf 'chat:\n  provider: 123\n' > "$tmp/opt/agnes/state/instance.yaml"; provider_error=invalid ;;
    esac
    missing_yaml=0
    runtime_rc=0
    if [ "$provider_case" = missing-yaml ]; then missing_yaml=1; provider_error=dependency; fi
    if [ "$provider_case" = runtime-unavailable ]; then runtime_rc=125; provider_error=runtime; fi
    rc=0
    TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
        READYZ_STATE_DIR="$readyz_state_dir" FAKE_TOPOLOGY=single \
        FAKE_PROVIDER_MISSING_YAML="$missing_yaml" FAKE_PROVIDER_RUNTIME_RC="$runtime_rc" \
        WEBHOOK_URL="http://hook.invalid/x" PATH="$fake_bin:$PATH" \
        bash "$sandboxed" || rc=$?
    if [ -z "$provider_error" ]; then
        [ "$rc" -eq 0 ] || fail "provider-$provider_case: a host without Docker chat must upgrade without host PyYAML"
        grep -qF "docker compose up -d" "$transcript" || fail "provider-$provider_case: application must adopt"
        grep -qF -- "--profile apps" "$transcript" && fail "provider-$provider_case: an unset provider must not select Docker chat"
        [ ! -s "$curl_called_file" ] || fail "provider-$provider_case: valid provider must not alert"
    else
        if [ "$provider_case" = pin-retired ]; then
            grep -qF -- "--mount" "$transcript" && fail "provider-pin-retired: pin must bypass writable Docker config"
        fi
        [ "$rc" -ne 0 ] || fail "provider-$provider_case: invalid config must stop adoption"
        grep -qF "docker compose up -d" "$transcript" && fail "provider-$provider_case: serving release must remain"
        [ "$(wc -l < "$curl_called_file" | tr -d ' ')" = 1 ] || fail "provider-$provider_case: failure must alert once"
        grep -qiF "$provider_error" "$transcript" || fail "provider-$provider_case: alert must identify the failure"
        grep -qF secret-sentinel "$transcript" && fail "provider-$provider_case: logs must not expose config contents"
    fi
    printf 'OK: provider-%s\n' "$provider_case"
    rm -rf "$tmp"
done
fi

if scenario_selected native; then
for native_case in build-failed old-sidecar ready overlay-build-failed overlay-old-sidecar overlay-ready; do
    run_scenario "native-$native_case"
    if [[ "$native_case" == overlay-* ]]; then
        printf 'chat:\n  provider: " docker "\n' > "$tmp/opt/agnes/state/instance.yaml"
    else
        printf 'AGNES_CHAT_PROVIDER=docker\n' >> "$tmp/opt/agnes/.env"
        printf 'chat: [secret-sentinel\n' > "$tmp/opt/agnes/state/instance.yaml"
    fi
    native_helper="$tmp/opt/agnes/scripts/ops/agnes-chat-sandbox-image.sh"
    cat > "$native_helper" <<'NATIVE'
#!/bin/bash
printf 'native-builder\n' >> "$TRANSCRIPT"
exit "${FAKE_NATIVE_BUILD_RC:-0}"
NATIVE
    chmod +x "$native_helper"
    build_rc=0
    probe_rc=0
    [[ "$native_case" == *build-failed ]] && build_rc=1
    [[ "$native_case" == *old-sidecar ]] && probe_rc=1
    rc=0
    TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
        READYZ_STATE_DIR="$readyz_state_dir" \
        FAKE_TOPOLOGY=role_split FAKE_API_REPLICA_LIST=$'api1\napi2' \
        FAKE_HAS_MIGRATE=1 FAKE_HAS_APPS=1 \
        FAKE_NATIVE_BUILD_RC="$build_rc" FAKE_NATIVE_PROBE_RC="$probe_rc" \
        WEBHOOK_URL="http://hook.invalid/x" PATH="$fake_bin:$PATH" \
        bash "$sandboxed" || rc=$?
    if [[ "$native_case" == *ready ]]; then
        [ "$rc" -eq 0 ] || fail "native-ready: compatible stack must adopt"
        grep -qF -- "--profile apps up -d --no-deps --wait" "$transcript" \
            || fail "native-ready: Docker chat must preserve the apps profile"
        sidecar_line=$(line_num "up -d --no-deps --wait --wait-timeout")
        migrate_line=$(line_num "run --rm --no-deps -T migrate")
        gateway_line=$(line_num "up -d --no-deps worker gateway")
        [ -n "$sidecar_line" ] && [ -n "$migrate_line" ] && [ -n "$gateway_line" ] \
            || fail "native-ready: sidecar, migration and gateway must all run"
        [ "$sidecar_line" -lt "$migrate_line" ] && [ "$migrate_line" -lt "$gateway_line" ] \
            || fail "native-ready: validate sidecar before migration and gateway adoption"
    else
        [ "$rc" -ne 0 ] || fail "native-$native_case: failed preparation must refuse adoption"
        grep -qF "up -d --no-deps worker gateway" "$transcript" \
            && fail "native-$native_case: gateway must keep serving its existing release"
        grep -qF "run --rm --no-deps -T migrate" "$transcript" \
            && fail "native-$native_case: failed runtime preparation must not change schema"
    fi
    printf 'OK: native-%s\n' "$native_case"
    rm -rf "$tmp"
done
fi

if scenario_selected native-no-drift-missing; then
run_scenario native-no-drift-missing
printf 'AGNES_CHAT_PROVIDER=docker\n' >> "$tmp/opt/agnes/.env"
native_helper="$tmp/opt/agnes/scripts/ops/agnes-chat-sandbox-image.sh"
cat > "$native_helper" <<'NATIVE'
#!/bin/bash
printf 'native-builder\n' >> "$TRANSCRIPT"
exit 1
NATIVE
chmod +x "$native_helper"
rc=0
TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    READYZ_STATE_DIR="$readyz_state_dir" FAKE_TOPOLOGY=single \
    FAKE_TAG_ID=sha256:sameimage000 FAKE_RUNNING_IMAGE_ID=sha256:sameimage000 \
    FAKE_SANDBOX_MISSING=1 WEBHOOK_URL="" PATH="$fake_bin:$PATH" \
    bash "$sandboxed" || rc=$?
[ "$rc" -eq 0 ] || fail "native-no-drift-missing: a retry failure must keep the running app"
grep -qxF native-builder "$transcript" \
    || fail "native-no-drift-missing: a missing sandbox must retry without image drift"
grep -qF "docker compose up -d" "$transcript" \
    && fail "native-no-drift-missing: a retry must not replace the running app"
echo "OK: native-no-drift-missing"
rm -rf "$tmp"
fi

if scenario_selected handoff; then
for handoff_case in ready build-failed probe-failed helper-missing copy-failed chmod-failed install-failed kai-provider; do
    run_scenario "driver-handoff-$handoff_case"
    canonical_driver="$tmp/usr-local-bin/agnes-auto-upgrade.sh"
    host_artifacts="$tmp/host-artifacts"
    mkdir -p "$host_artifacts/scripts/ops"
    sandbox_host_paths "$tmp" "$(dirname "$script")/agnes-compose-file.sh" > "$host_artifacts/scripts/ops/agnes-compose-file.sh"
    cp "$sandboxed" "$host_artifacts/agnes-auto-upgrade.sh"
    cat > "$host_artifacts/scripts/ops/agnes-chat-sandbox-image.sh" <<'NATIVE'
#!/bin/bash
printf 'native-builder\n' >> "$TRANSCRIPT"
exit "${FAKE_NATIVE_BUILD_RC:-0}"
NATIVE
    chmod +x "$host_artifacts/scripts/ops/agnes-chat-sandbox-image.sh"
    [ "$handoff_case" != helper-missing ] || rm "$host_artifacts/scripts/ops/agnes-chat-sandbox-image.sh"
    printf 'chat:\n  provider: docker\n' > "$tmp/opt/agnes/state/instance.yaml"
    printf 'serving-compose\n' > "$tmp/opt/agnes/docker-compose.yml"
    printf 'candidate-compose\n' > "$host_artifacts/docker-compose.yml"
    printf 'serving-config\n' > "$tmp/opt/agnes/.agnes-config-applied"
    printf 'serving-config-hash\n' > "$tmp/opt/agnes/state/config-hash"
    sandbox_host_paths "$tmp" /dev/stdin > "$canonical_driver" <<'LEGACY'
#!/bin/bash
set -euo pipefail
cd /opt/agnes
exec 9>/var/lock/agnes-auto-upgrade.lock
flock -n 9
CHAT_PROVIDER=${LEGACY_CHAT_PROVIDER:-}
[ -z "$CHAT_PROVIDER" ] || prepare_native_sidecar() { :; }
EXTRACT_CID=$(docker create candidate@sha256:pinned)
trap 'docker rm -f "$EXTRACT_CID" >/dev/null 2>&1 || true' EXIT
docker cp "$EXTRACT_CID:/opt/agnes-host/scripts/ops/agnes-compose-file.sh" scripts/ops/agnes-compose-file.sh.new
mv -f scripts/ops/agnes-compose-file.sh.new scripts/ops/agnes-compose-file.sh
. /opt/agnes/scripts/ops/agnes-compose-file.sh
printf 'legacy-release-config-loop\n' >> "$TRANSCRIPT"
docker compose run --rm --no-deps -T migrate
docker compose up -d --no-deps worker gateway
printf 'candidate-config\n' > .agnes-config-applied
printf 'candidate-config-hash\n' > state/config-hash
LEGACY
    chmod +x "$canonical_driver"
    cp "$canonical_driver" "$tmp/legacy-driver"
    printf '#!/bin/bash\nexit 0\n' > "$fake_bin/prepare_native_sidecar"
    chmod +x "$fake_bin/prepare_native_sidecar"
    cat > "$fake_bin/flock" <<'FLOCK'
#!/usr/bin/env bash
exec "$(dirname "$0")/runtime-python" -c 'import fcntl, sys; fcntl.flock(int(sys.argv[-1]), fcntl.LOCK_EX | fcntl.LOCK_NB)' "$@"
FLOCK
    chmod +x "$fake_bin/flock"
    legacy_chat_provider=""
    case "$handoff_case" in
        kai-provider)
            legacy_chat_provider=kai-agent
            printf 'AGNES_CHAT_PROVIDER=kai-agent\n' >> "$tmp/opt/agnes/.env"
            ;;
        copy-failed) rm "$host_artifacts/agnes-auto-upgrade.sh" ;;
        chmod-failed|install-failed)
            command_name=chmod
            [ "$handoff_case" != install-failed ] || command_name=mv
            command_path=$(command -v "$command_name")
            {
                printf '#!/usr/bin/env bash\n'
                printf 'case "$*" in *usr-local-bin/agnes-auto-upgrade.sh*) exit 1 ;; esac\n'
                printf 'exec %q "$@"\n' "$command_path"
            } > "$fake_bin/$command_name"
            chmod +x "$fake_bin/$command_name"
            ;;
    esac
    rc=0
    TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
        READYZ_STATE_DIR="$readyz_state_dir" FAKE_EXTRACT_CID=extractcid123 \
        FAKE_HOST_ARTIFACTS_DIR="$host_artifacts" PATH="$fake_bin:$PATH" \
        LEGACY_CHAT_PROVIDER="$legacy_chat_provider" \
        bash "$canonical_driver" || rc=$?
    case "$handoff_case" in
        copy-failed|chmod-failed|install-failed)
            [ "$rc" -ne 0 ] || fail "driver-handoff-$handoff_case: installation failure must stop the old process"
            cmp -s "$canonical_driver" "$tmp/legacy-driver" \
                || fail "driver-handoff-$handoff_case: installation failure must retain the installed driver"
            ;;
        *)
            [ "$rc" -eq 0 ] || fail "driver-handoff-$handoff_case: bootstrap must exit successfully"
            cmp -s "$canonical_driver" "$host_artifacts/agnes-auto-upgrade.sh" \
                || fail "driver-handoff-$handoff_case: bootstrap must install the candidate driver"
            [ -x "$canonical_driver" ] || fail "driver-handoff-$handoff_case: installed driver must be executable"
            ;;
    esac
    [ ! -e "$canonical_driver.new" ] || fail "driver-handoff-$handoff_case: bootstrap must remove its temporary install"
    [ "$(cat "$tmp/opt/agnes/docker-compose.yml")" = serving-compose ] \
        || fail "driver-handoff-$handoff_case: bootstrap must preserve release configuration"
    [ "$(cat "$tmp/opt/agnes/.agnes-config-applied")" = serving-config ] \
        || fail "driver-handoff-$handoff_case: bootstrap must preserve the applied marker"
    [ "$(cat "$tmp/opt/agnes/state/config-hash")" = serving-config-hash ] \
        || fail "driver-handoff-$handoff_case: bootstrap must preserve the published config hash"
    grep -qF 'docker rm -f extractcid123' "$transcript" \
        || fail "driver-handoff-$handoff_case: bootstrap must run the old extraction cleanup"
    grep -qE 'legacy-release-config-loop|docker compose|native-builder' "$transcript" \
        && fail "driver-handoff-$handoff_case: the old process must stop before release application"
    "$runtime_python" -c 'import fcntl, sys; handle = open(sys.argv[1], "a"); fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)' "$tmp/agnes-auto-upgrade.lock" \
        || fail "driver-handoff-$handoff_case: the old process must release its lock"
    case "$handoff_case" in
        copy-failed|chmod-failed|install-failed)
            printf 'OK: driver-handoff-%s\n' "$handoff_case"
            rm -rf "$tmp"
            continue
            ;;
    esac
    : > "$transcript"
    build_rc=0
    probe_rc=0
    [ "$handoff_case" != build-failed ] || build_rc=1
    [ "$handoff_case" != probe-failed ] || probe_rc=1
    rc=0
    TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
        READYZ_STATE_DIR="$readyz_state_dir" FAKE_EXTRACT_CID=extractcid123 \
        FAKE_HOST_ARTIFACTS_DIR="$host_artifacts" \
        FAKE_TOPOLOGY=role_split FAKE_API_REPLICA_LIST=$'api1\napi2' \
        FAKE_HAS_MIGRATE=1 FAKE_HAS_APPS=1 \
        FAKE_NATIVE_BUILD_RC="$build_rc" FAKE_NATIVE_PROBE_RC="$probe_rc" \
        PATH="$fake_bin:$PATH" bash "$canonical_driver" || rc=$?
    if [ "$handoff_case" = ready ]; then
        [ "$rc" -eq 0 ] || fail "driver-handoff-ready: the next tick must adopt the candidate"
        builder_line=$(line_num native-builder)
        probe_line=$(line_num 'gateway python -c')
        migrate_line=$(line_num 'run --rm --no-deps -T migrate')
        gateway_line=$(line_num 'up -d --no-deps worker gateway')
        [ -n "$builder_line" ] && [ -n "$probe_line" ] && [ -n "$migrate_line" ] && [ -n "$gateway_line" ] \
            || fail "driver-handoff-ready: the next tick must build, probe, migrate and adopt"
        [ "$builder_line" -lt "$probe_line" ] && [ "$probe_line" -lt "$migrate_line" ] && [ "$migrate_line" -lt "$gateway_line" ] \
            || fail "driver-handoff-ready: native preparation must precede migration and adoption"
        [ "$(cat "$tmp/opt/agnes/.agnes-config-applied")" != serving-config ] \
            || fail "driver-handoff-ready: successful adoption must update the applied marker"
        [ "$(cat "$tmp/opt/agnes/state/config-hash")" != serving-config-hash ] \
            || fail "driver-handoff-ready: successful adoption must publish the config hash"
    else
        [ "$rc" -ne 0 ] || fail "driver-handoff-$handoff_case: the next tick must refuse an unready runtime"
        grep -qE 'run --rm --no-deps -T migrate|up -d --no-deps worker gateway' "$transcript" \
            && fail "driver-handoff-$handoff_case: refusal must preserve the schema and serving release"
        [ "$(cat "$tmp/opt/agnes/.agnes-config-applied")" = serving-config ] \
            || fail "driver-handoff-$handoff_case: refusal must preserve the applied marker"
        [ "$(cat "$tmp/opt/agnes/state/config-hash")" = serving-config-hash ] \
            || fail "driver-handoff-$handoff_case: refusal must preserve the published config hash"
        if [ "$handoff_case" = kai-provider ]; then
            grep -qiF unsupported "$transcript" \
                || fail "driver-handoff-kai-provider: the candidate driver must alert on a kai-agent pin"
        fi
    fi
    printf 'OK: driver-handoff-%s\n' "$handoff_case"
    rm -rf "$tmp"
done
fi

if scenario_selected resolver-callers; then
run_scenario resolver-callers
for resolver_caller in sh startup-script.sh agnes-state-applier.sh "$tmp/custom/agnes-auto-upgrade.sh"; do
    result=$(TRANSCRIPT="$transcript" PATH="$fake_bin:$PATH" sh -c '. "$1"; command -v agnes_config_hash >/dev/null; printf "resolver-returned\n"' "$resolver_caller" "$tmp/opt/agnes/scripts/ops/agnes-compose-file.sh")
    [ "$result" = resolver-returned ] || fail "resolver-callers: generic POSIX callers must continue after sourcing"
done
[ ! -s "$transcript" ] || fail "resolver-callers: generic POSIX callers must not bootstrap a driver"
echo "OK: resolver-callers"
rm -rf "$tmp"
fi

if scenario_selected spa-assets; then
for spa_case in degraded blocked moving-tag; do
    run_scenario "spa-$spa_case"
    host_artifacts="$tmp/host-artifacts"
    store="$tmp/opt/agnes/static/spa-static"
    mkdir -p "$host_artifacts/scripts/ops" "$store/static"
    printf 'previous bytes\n' > "$store/static/previous.js"
    printf 'raise SystemExit(1)\n' > "$host_artifacts/scripts/ops/agnes_publish_spa_assets.py"
    printf 'old-config\n' > "$tmp/opt/agnes/.agnes-config-applied"
    cat > "$fake_bin/mv" <<'FAKE'
#!/bin/bash
if [ "$1" = "-T" ]; then
    [ "${FAKE_DETACH_FAIL:-0}" != 1 ] || exit 1
    shift
fi
exec /bin/mv "$@"
FAKE
    chmod +x "$fake_bin/mv"
    detach_fail=0
    extract_image=sha256:newimage000
    [ "$spa_case" != blocked ] || detach_fail=1
    [ "$spa_case" != moving-tag ] || extract_image=sha256:refreshimage000

    rc=0
    TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
        READYZ_STATE_DIR="$readyz_state_dir" \
        FAKE_HAS_CADDY=1 FAKE_DETACH_FAIL="$detach_fail" \
        FAKE_EXTRACT_CID=extractcid123 FAKE_EXTRACT_IMAGE_ID="$extract_image" \
        FAKE_HOST_ARTIFACTS_DIR="$host_artifacts" \
        PATH="$fake_bin:$PATH" WEBHOOK_URL="" bash "$sandboxed" || rc=$?

    case "$spa_case" in
        degraded)
            [ "$rc" -eq 0 ] && [ ! -e "$store" ] || fail "publisher failure must detach the public store"
            grep -qF 'docker compose up -d' "$transcript" || fail "safe fallback must allow application upgrade"
            ;;
        blocked)
            [ "$rc" -ne 0 ] && [ -f "$store/static/previous.js" ] || fail "failed detachment must preserve the store and fail"
            grep -qF 'docker compose up -d' "$transcript" && fail "unsafe cache must hold the serving release"
            ;;
        moving-tag)
            [ "$rc" -eq 0 ] && [ -f "$store/static/previous.js" ] || fail "tag drift must defer without touching the store"
            [ "$(cat "$tmp/opt/agnes/.agnes-config-applied")" = old-config ] || fail "tag drift must preserve the applied config"
            grep -qE 'docker compose up -d|unsafe SPA store' "$transcript" && fail "tag drift must neither deploy nor page"
            ;;
    esac
    printf 'OK: spa-%s\n' "$spa_case"
    rm -rf "$tmp"
done
fi

if scenario_selected spa-startup; then
run_scenario spa-startup
APP_DIR="$tmp/opt/agnes"
IMAGE_REPO=fixture
IMAGE_TAG=fixture
EFFECTIVE_AGNES_TAG=$IMAGE_TAG
EXTRACT_CONTAINER=extractcid123
export APP_DIR IMAGE_REPO IMAGE_TAG EFFECTIVE_AGNES_TAG EXTRACT_CONTAINER
mkdir -p "$APP_DIR/static"
awk '/^if command -v agnes_publish_spa_or_detach / { capture=1 } capture { if (/^COMPOSE_UP_OK=0/) exit; print }' \
    "$repo_root/infra/modules/customer-instance/startup-script.sh.tpl" | sed 's/\$\$/\$/g' > "$tmp/spa-startup.sh"
cat > "$fake_bin/docker" <<'FAKE'
#!/bin/bash
printf 'docker %s\n' "$*" >> "$TRANSCRIPT"
case "$1:$2:$5" in
    image:inspect:fixture:pinned) printf 'sha256:pinned\n' ;;
    image:inspect:*|inspect:--format:*) printf 'sha256:fixture\n' ;;
    create:sha256:pinned:*) printf 'pinnedcid456\n' ;;
    rm:pinnedcid456:*) ;;
    *) exit 1 ;;
esac
FAKE
chmod +x "$fake_bin/docker"
PATH="$fake_bin:$PATH" TRANSCRIPT="$transcript" bash -c '. "$APP_DIR/scripts/ops/agnes-compose-file.sh"; . "$1"' _ "$tmp/spa-startup.sh" \
    || fail "missing publisher must not block startup"
printf 'from pathlib import Path\nimport sys\nPath(sys.argv[1]).joinpath("published").write_text(sys.argv[2])\n' > "$APP_DIR/scripts/ops/agnes_publish_spa_assets.py"
mkdir -p "$APP_DIR/static/spa-static"
PATH="$fake_bin:$PATH" TRANSCRIPT="$transcript" bash -c '. "$APP_DIR/scripts/ops/agnes-compose-file.sh"; . "$1"' _ "$tmp/spa-startup.sh" \
    || fail "publisher from the boot image must not block startup"
[ "$(cat "$APP_DIR/static/spa-static/published")" = extractcid123 ] || fail "startup must publish assets from the default boot image"
PATH="$fake_bin:$PATH" TRANSCRIPT="$transcript" EFFECTIVE_AGNES_TAG=pinned bash -c '. "$APP_DIR/scripts/ops/agnes-compose-file.sh"; . "$1"' _ "$tmp/spa-startup.sh" \
    || fail "operator-pinned publisher must not block startup"
[ "$(cat "$APP_DIR/static/spa-static/published")" = pinnedcid456 ] || fail "startup must publish assets from the operator-pinned boot image"
grep -qxF 'docker rm pinnedcid456' "$transcript" || fail "startup must clean up the temporary pinned container"
printf 'raise SystemExit(1)\n' > "$APP_DIR/scripts/ops/agnes_publish_spa_assets.py"
PATH="$fake_bin:$PATH" TRANSCRIPT="$transcript" bash -c '. "$APP_DIR/scripts/ops/agnes-compose-file.sh"; . "$1"' _ "$tmp/spa-startup.sh" \
    || fail "safe fallback must allow application startup"
[ ! -e "$APP_DIR/static/spa-static" ] || fail "startup failure must detach the public store"
echo "OK: spa-startup"
rm -rf "$tmp"
fi

for section_id in "${!section_group[@]}"; do
    [ -n "${sections_seen[$section_id]:-}" ] \
        || { echo "FAIL: section '$section_id' is assigned to a group but has no scenario block"; exit 1; }
done
[ "$sections_run" -gt 0 ] && [ "$scenarios_run" -gt 0 ] \
    || { echo "FAIL: group '$group' ran no scenarios"; exit 1; }
echo "OK: group $group ($sections_run sections, $scenarios_run scenario setups)"
