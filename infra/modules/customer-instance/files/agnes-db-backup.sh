#!/bin/bash
# Daily system.duckdb backup + canary restore-verification.
#
# Copies the live DB file + WAL to /data/backups/system-duckdb/<YYYYMMDD>/
# and then PROVES the copy is restorable: agnes-db-verify.py opens a scratch
# copy (replaying the WAL), checks row counts, and exercises the statement
# classes that failed during the 2026-06 index-corruption incident. A backup
# that exists but cannot be opened is not a backup — and a failing verify is
# also the earliest available signal of silent on-disk corruption.
#
# Complements (does not replace) disk-level PD snapshots: a snapshot
# preserves a corrupted file faithfully; this catches the corruption.
#
# Forward reference: once the DuckLake catalog lands (a later wave), its
# metadata lives in this same Postgres instance, so this pg_dump already
# covers it — no separate backup path will be needed then.
set -u
cd /
MODE="${1:---daily}"
[ -f /etc/agnes-watchdog.env ] && . /etc/agnes-watchdog.env
WEBHOOK_URL="${WEBHOOK_URL:-}"
# Overridable only for the bash test harness (tests/test_db_backup_pg_canary.sh)
# — production always uses the defaults below.
INSTANCE_YAML="${AGNES_DB_BACKUP_INSTANCE_YAML:-/data/state/instance.yaml}"
STATIC_INSTANCE_YAML=/opt/agnes/config/instance.yaml
SYSTEMD_DIR=/etc/systemd/system
DEFAULT_DAILY_SCHEDULE="*-*-* 03:17:00"
DEFAULT_FULL_RESTORE_SCHEDULE="Sun 19:00:00"
DEFAULT_QUICK_CHECK_SKIP_TABLE_DATA="corpus_chunks"
SCHEDULE_MAX_LENGTH=64
FULL_RESTORE_DB=agnes_backup_canary
QUICK_CHECK_DB=agnes_backup_canary_quick
POSTGRES_CONTAINER="${AGNES_DB_BACKUP_POSTGRES_CONTAINER:-agnes-postgres-1}"
HOST=$(hostname)
STAGE="${ENV_STAGE:-}"
if [ -z "$STAGE" ]; then
    STAGE=$(grep -E '^AGNES_DEPLOYMENT_ENV=' /opt/agnes/.env 2>/dev/null | cut -d= -f2 | tr -d '"')
fi
case "$STAGE" in
  prod*) EMOJI=$(printf '\xf0\x9f\x94\xb4');;
  dev*)  EMOJI=$(printf '\xf0\x9f\x9f\xa1');;
  *)     EMOJI=$(printf '\xe2\x9a\xaa'); STAGE="${STAGE:-unknown}";;
esac
LABEL="${ENV_LABEL:-$EMOJI ${STAGE^^} ($HOST)}"
APP_UID=999

as_app_uid() {
    setpriv --reuid="$APP_UID" --regid="$APP_UID" --clear-groups -- "$@"
}

write_as_app_uid() {
    as_app_uid sh -c 'rm -f "$1.partial"; dd of="$1.partial" conv=excl bs=1M status=none && mv -fT "$1.partial" "$1" || { rc=$?; rm -f "$1.partial"; exit "$rc"; }' sh "$1"
}

run_logged_as_app_uid() {
    local log="$1"
    shift
    write_as_app_uid "$log" < /dev/null || return 1
    "$@" 2>&1 | write_as_app_uid "$log"
    local -a statuses=("${PIPESTATUS[@]}")
    [ "${statuses[0]}" -eq 0 ] && [ "${statuses[1]}" -eq 0 ]
}

copy_from_app_container() {
    docker exec agnes-app-1 cat "$1" | write_as_app_uid "$2"
    local -a statuses=("${PIPESTATUS[@]}")
    if [ "${statuses[0]}" -ne 0 ] || [ "${statuses[1]}" -ne 0 ]; then
        as_app_uid rm -f "$2"
        return 1
    fi
}

# --- Postgres side-car detection + pg_dump/restore-canary helpers ---------
#
# Mirrors startup-script.sh.tpl's PERSISTED_BACKEND check: read
# instance.yaml::database.backend with the same sed pattern, then confirm
# the side-car container is actually up (a backend value can persist across
# a reboot or mid-migration state even when the container isn't running).
agnes_database_backend() {
    python3 -c 'import sys, yaml
try:
    data = yaml.safe_load(open(sys.argv[1]).read()) or {}
except yaml.YAMLError:
    data = {}
database = data.get("database") if isinstance(data, dict) else None
backend = database.get("backend") if isinstance(database, dict) else None
print(backend if isinstance(backend, str) else "")' "$1" 2>/dev/null && return 0
    awk -v quote="'" '/^[^ \t#]/ { in_database = ($0 ~ /^database:[ \t]*(#.*)?$/); child = -1; next } !in_database || /^[ \t]*(#.*)?$/ { next } { match($0, /^[ \t]*/); if (child < 0) child = RLENGTH; if (RLENGTH != child) next; line = substr($0, RLENGTH + 1); if (line !~ /^backend:/) next; sub(/^backend:[ \t]*/, "", line); sub(/[ \t]+#.*$/, "", line); gsub(/"/, "", line); gsub(quote, "", line); sub(/[ \t]+$/, "", line); print line; exit }' "$1" 2>/dev/null
}

agnes_daily_backup_retention_raw() {
    [ -f "$1" ] || return 0
    python3 -c 'import sys, yaml
try:
    data = yaml.safe_load(open(sys.argv[1]).read()) or {}
except (OSError, yaml.YAMLError):
    data = {}
section = data.get("retention") if isinstance(data, dict) else None
if isinstance(section, dict) and "daily_backups_days" in section:
    value = section["daily_backups_days"]
    print(value if isinstance(value, int) and not isinstance(value, bool) else "invalid")' "$1" 2>/dev/null \
        || awk '/^[^ \t#]/ { in_section = ($0 ~ /^retention:[ \t]*(#.*)?$/); child = -1; next } !in_section || /^[ \t]*(#.*)?$/ { next } { match($0, /^[ \t]*/); if (child < 0) child = RLENGTH; if (RLENGTH != child) next; line = substr($0, RLENGTH + 1); if (line !~ /^daily_backups_days:/) next; sub(/^daily_backups_days:[ \t]*/, "", line); sub(/[ \t]+#.*$/, "", line); sub(/[ \t]+$/, "", line); print (line == "" ? "invalid" : line); exit }' "$1" 2>/dev/null
}

agnes_daily_backup_retention_days() {
    local days="" source
    for source in "$@"; do
        days=$(agnes_daily_backup_retention_raw "$source")
        [ -n "$days" ] && break
    done
    if [[ "$days" =~ ^[1-9][0-9]{0,4}$ ]]; then
        echo "$days"
    else
        echo 8
    fi
}

agnes_backup_setting_raw() {
    [ -f "$1" ] || return 0
    python3 -c 'import sys, yaml
try:
    data = yaml.safe_load(open(sys.argv[1]).read()) or {}
except (OSError, yaml.YAMLError):
    data = {}
section = data.get("backup") if isinstance(data, dict) else None
value = section.get(sys.argv[2]) if isinstance(section, dict) else None
print(value if isinstance(value, str) else "")' "$1" "$2" 2>/dev/null \
        || awk -v key="$2" -v quote="'" '/^[^ \t#]/ { in_section = ($0 ~ /^backup:[ \t]*(#.*)?$/); child = -1; next } !in_section || /^[ \t]*(#.*)?$/ { next } { match($0, /^[ \t]*/); if (child < 0) child = RLENGTH; if (RLENGTH != child) next; line = substr($0, RLENGTH + 1); if (index(line, key ":") != 1) next; sub(/^[^:]*:[ \t]*/, "", line); sub(/[ \t]+#.*$/, "", line); gsub(/"/, "", line); gsub(quote, "", line); sub(/[ \t]+$/, "", line); print line; exit }' "$1" 2>/dev/null
}

agnes_backup_setting() {
    local key="$1" default="$2" value source
    for source in "$INSTANCE_YAML" "$STATIC_INSTANCE_YAML"; do
        value=$(agnes_backup_setting_raw "$source" "$key")
        if [ -n "$value" ]; then
            echo "$value"
            return 0
        fi
    done
    echo "$default"
}

agnes_valid_calendar() {
    [ "${#1}" -le "$SCHEDULE_MAX_LENGTH" ] \
        && [[ "$1" =~ ^[A-Za-z0-9*,:/~.\ _-]+$ ]] \
        && systemd-analyze calendar "$1" >/dev/null 2>&1
}

agnes_write_timer_schedule() {
    local timer="$1" key="$2" default="$3" value dir file wanted rc=0
    value=$(agnes_backup_setting "$key" "$default")
    if ! agnes_valid_calendar "$value"; then
        logger -t agnes-db-backup "backup.$key is not a valid systemd calendar, using the default"
        value="$default"
        rc=1
    fi
    dir="$SYSTEMD_DIR/$timer.d"
    file="$dir/schedule.conf"
    wanted=$(printf '[Timer]\nOnCalendar=\nOnCalendar=%s' "$value")
    [ "$(cat "$file" 2>/dev/null)" = "$wanted" ] && return "$rc"
    mkdir -p "$dir" && printf '%s\n' "$wanted" > "$file" || rc=1
    return "$rc"
}

agnes_apply_schedule() {
    local rc=0
    agnes_write_timer_schedule agnes-db-backup.timer daily_schedule "$DEFAULT_DAILY_SCHEDULE" || rc=1
    agnes_write_timer_schedule agnes-db-restore-full.timer full_restore_schedule "$DEFAULT_FULL_RESTORE_SCHEDULE" || rc=1
    if [ "$(systemctl show -p NeedDaemonReload --value agnes-db-backup.timer)" = yes ] \
        || [ "$(systemctl show -p NeedDaemonReload --value agnes-db-restore-full.timer)" = yes ]; then
        systemctl daemon-reload || rc=1
    fi
    return "$rc"
}

agnes_quick_check_skip_tables() {
    local tables table
    tables=$(agnes_backup_setting quick_check_skip_table_data "$DEFAULT_QUICK_CHECK_SKIP_TABLE_DATA")
    read -r -a table <<< "${tables//,/ }"
    local name
    for name in "${table[@]}"; do
        if ! [[ "$name" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]]; then
            logger -t agnes-db-backup "backup.quick_check_skip_table_data is invalid, using the default"
            echo "$DEFAULT_QUICK_CHECK_SKIP_TABLE_DATA"
            return 0
        fi
    done
    printf '%s\n' "${table[*]}"
}

agnes_quick_check_skip_relations() {
    { printf '\\set skip %s\n' "'$1'"; cat <<'SQL'; } | docker exec -i -e PGCLIENTENCODING="$2" -e PGOPTIONS="-c search_path=pg_catalog" "$POSTGRES_CONTAINER" psql -U agnes -d "$QUICK_CHECK_DB" -X -tA -v ON_ERROR_STOP=1 -f -
WITH RECURSIVE edges(child, parent) AS (
    SELECT conrelid, confrelid FROM pg_constraint WHERE contype = 'f'
    UNION ALL
    SELECT i.inhrelid, i.inhparent FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid WHERE c.relispartition
), skipped(oid) AS (
    SELECT c.oid FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public' AND c.relname = ANY (string_to_array(:'skip', ' '))
    UNION
    SELECT edges.child FROM edges JOIN skipped ON edges.parent = skipped.oid
)
SELECT CASE WHEN s.oid IS NULL THEN '-' ELSE '+' END || regexp_replace(n.nspname || ' ' || c.relname, E'[\r\n]', ' ', 'g') || E'\n' || regexp_replace(substr(to_json(format('%I.%I', n.nspname, c.relname))::text, 2, length(to_json(format('%I.%I', n.nspname, c.relname))::text) - 2), E'[\\x7f-\\x9f]', '?', 'g')
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace LEFT JOIN skipped s ON s.oid = c.oid
WHERE c.relkind = 'r' AND n.nspname NOT IN ('pg_catalog', 'information_schema');
SQL
}

agnes_quick_check_skip_list() {
    local dump_file="$1" encoding="$2" rc=0
    if docker exec "$POSTGRES_CONTAINER" dropdb -U agnes --force --if-exists "$QUICK_CHECK_DB" >&2 \
        && docker exec "$POSTGRES_CONTAINER" createdb -U agnes "$QUICK_CHECK_DB"; then
        if ! pg_restore_from_dump "$dump_file" -U agnes -d "$QUICK_CHECK_DB" --no-owner --schema-only >&2 \
            || ! agnes_quick_check_skip_relations "$(agnes_quick_check_skip_tables)" "$encoding"; then
            rc=1
        fi
    else
        rc=1
    fi
    docker exec "$POSTGRES_CONTAINER" dropdb -U agnes --force --if-exists "$QUICK_CHECK_DB" >&2 || rc=1
    return "$rc"
}

agnes_send_alert() {
    [ -n "$WEBHOOK_URL" ] || return 0
    local esc
    esc=$(printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g' | awk '{printf "%s\\n", $0}')
    curl -sf -m 10 -X POST -H 'Content-Type: application/json' \
        -d "{\"text\": \"$esc\"}" "$WEBHOOK_URL" >/dev/null 2>&1 \
        || logger -t agnes-db-backup "webhook send failed"
}

agnes_sweep_old_backups() {
    local root="$1" skip_name="$2" keep="$3" listing sorted name rc=0 kept=0
    local -a names
    listing=$(as_app_uid find "$root" -mindepth 1 -maxdepth 1 -type d -name '20[0-9][0-9][0-9][0-9][0-9][0-9]' -printf '%f\n') || return 1
    sorted=$(printf '%s\n' "$listing" | sort -r) || return 1
    mapfile -t names <<< "$sorted"
    for name in "${names[@]}"; do
        [ -n "$name" ] || continue
        [ "$name" = "$skip_name" ] && continue
        if [ "$kept" -lt "$keep" ]; then
            kept=$((kept + 1))
            continue
        fi
        as_app_uid rm -rf -- "${root:?}/$name" || rc=1
    done
    return "$rc"
}

pg_backend_active() {
    local backend
    backend=$(agnes_database_backend "$INSTANCE_YAML")
    [ "$backend" = "side_car" ] || return 1
    docker ps --format '{{.Names}}' 2>/dev/null | grep -Fxq "$POSTGRES_CONTAINER"
}

# pg_dump the control-plane DB in custom format (-F c) — pg_restore-able and
# compressed. Runs via `docker exec` against the side-car's own pg_dump
# binary; no host-side postgres client is required. See the header comment
# for why no password is passed.
pg_dump_backup() {
    local dest="$1" stderr_file dump_rc write_rc log_rc
    stderr_file=$(mktemp -p /tmp) || return 1
    docker exec "$POSTGRES_CONTAINER" pg_dump -U agnes -F c agnes 2> "$stderr_file" \
        | write_as_app_uid "$dest/agnes-postgres.dump"
    dump_rc=${PIPESTATUS[0]} write_rc=${PIPESTATUS[1]}
    write_as_app_uid "$dest/pg-backup.log" < "$stderr_file"
    log_rc=$?
    rm -f "$stderr_file"
    if [ "$dump_rc" -ne 0 ] || [ "$write_rc" -ne 0 ]; then
        as_app_uid rm -f "$dest/agnes-postgres.dump"
        return 1
    fi
    [ "$log_rc" -eq 0 ]
}

pg_restore_from_dump() {
    local dump_file="$1"
    shift
    as_app_uid env --default-signal=PIPE cat -- "$dump_file" | docker exec -i "$POSTGRES_CONTAINER" pg_restore "$@"
    local -a statuses=("${PIPESTATUS[@]}")
    [ "${statuses[1]}" -eq 0 ] && { [ "${statuses[0]}" -eq 0 ] || [ "${statuses[0]}" -eq 141 ]; }
}

pg_restore_canary() {
    local dump_file="$1" canary_db="$2"
    shift 2
    local rc=0

    docker exec "$POSTGRES_CONTAINER" dropdb -U agnes --force --if-exists "$canary_db" >/dev/null 2>&1 || true

    if ! docker exec "$POSTGRES_CONTAINER" createdb -U agnes "$canary_db"; then
        return 1
    fi

    if ! pg_restore_from_dump "$dump_file" -U agnes -d "$canary_db" --no-owner "$@"; then
        docker exec "$POSTGRES_CONTAINER" dropdb -U agnes --force --if-exists "$canary_db" >/dev/null 2>&1 || true
        return 1
    fi

    local count
    count=$(docker exec "$POSTGRES_CONTAINER" psql -U agnes -d "$canary_db" -tAc 'SELECT count(*) FROM users;' 2>/dev/null | tr -d '[:space:]')
    if ! [[ "$count" =~ ^[0-9]+$ ]]; then
        rc=1
    fi

    docker exec "$POSTGRES_CONTAINER" dropdb -U agnes --force --if-exists "$canary_db" >/dev/null 2>&1 || true
    return "$rc"
}

pg_quick_check() {
    local dump_file="$1" work encoding list_container="/tmp/agnes-quick-check.list" rc=0

    pg_restore_from_dump "$dump_file" -f /dev/null || return 1

    work=$(mktemp -d) || return 1
    if ! pg_restore_from_dump "$dump_file" --list > "$work/toc" \
        || ! pg_restore_from_dump "$dump_file" --schema-only -f - > "$work/schema.sql" \
        || ! encoding=$(awk -F "'" '/^SET client_encoding = / { print $2; exit }' "$work/schema.sql") \
        || ! [[ "$encoding" =~ ^[A-Za-z0-9_]+$ ]] \
        || ! agnes_quick_check_skip_list "$dump_file" "$encoding" > "$work/skip" \
        || ! QUICK_CHECK_WORK="$work" awk 'BEGIN { work = ENVIRON["QUICK_CHECK_WORK"]; out = work "/skipped"; printf "" > out; while ((got = (getline key < (work "/skip"))) > 0) { if ((getline shown < (work "/skip")) <= 0) exit 1; mark = substr(key, 1, 1); key = substr(key, 2); if (key in known) { if (mark == "+" || (key in skipped)) exit 1; continue } known[key] = 1; if (mark == "+") skipped[key] = shown } if (got < 0) exit 1 } $2 == "0" && $4 == "TABLE" && $5 == "DATA" { tail = substr($0, index($0, " TABLE DATA ") + 12); hits = 0; hit_skipped = 0; for (i = 1; i <= length(tail); i++) if (substr(tail, i, 1) == " ") { key = substr(tail, 1, i - 1); if (key in known) { hits++; found = key; if (key in skipped) hit_skipped = 1 } } if (hit_skipped && hits > 1) exit 1; if (hit_skipped) { print skipped[found] > out; next } } { print }' "$work/toc" > "$work/filtered" \
        || ! docker exec -i "$POSTGRES_CONTAINER" sh -c "cat > $list_container" < "$work/filtered"; then
        rm -rf "$work"
        return 1
    fi
    echo "quick check skips the rows of:"
    LC_ALL=C sort "$work/skipped" || rc=1
    rm -rf "$work"

    pg_restore_canary "$dump_file" "$QUICK_CHECK_DB" -L "$list_container" || rc=1
    docker exec "$POSTGRES_CONTAINER" rm -f "$list_container" >/dev/null 2>&1 || true
    return "$rc"
}

agnes_newest_verified_dump_dir() {
    local name
    while read -r name; do
        if as_app_uid grep -q '^OK ' "$ROOT/$name/PG_STATUS" 2>/dev/null \
            && ! as_app_uid test -L "$ROOT/$name/agnes-postgres.dump" && as_app_uid test -s "$ROOT/$name/agnes-postgres.dump"; then
            echo "$ROOT/$name"
            return 0
        fi
    done < <(as_app_uid find "$ROOT" -mindepth 1 -maxdepth 1 -type d -name '20[0-9][0-9][0-9][0-9][0-9][0-9]' -printf '%f\n' | sort -r)
    return 1
}

agnes_write_full_restore_state() {
    local tmp
    tmp=$(mktemp "$FULL_RESTORE_DIR/state.XXXXXX") || return 1
    echo "$1 $(date -u +%FT%TZ) ${2:-}" > "$tmp" && mv -f "$tmp" "$FULL_RESTORE_STATE"
}

agnes_run_full_restore() {
    local dir status
    if ! pg_backend_active; then
        logger -t agnes-db-backup "full restore skipped: no Postgres side-car"
        return 0
    fi
    if ! mkdir -p -m 0750 "$FULL_RESTORE_DIR" || ! { exec 9> "$FULL_RESTORE_LOCK"; } 2>/dev/null; then
        agnes_send_alert "[agnes-db-backup] $LABEL | full-restore=FAILED cannot prepare $FULL_RESTORE_DIR"
        return 1
    fi
    if ! flock -n 9; then
        logger -t agnes-db-backup "full restore skipped: another one is running"
        return 0
    fi
    if ! dir=$(agnes_newest_verified_dump_dir); then
        logger -t agnes-db-backup "full restore skipped: no verified dump yet"
        return 0
    fi
    local prior=""
    case "$(cut -d' ' -f1 "$FULL_RESTORE_STATE" 2>/dev/null)" in
      FAILED|RUNNING) prior=prior=FAILED ;;
    esac
    if ! agnes_write_full_restore_state RUNNING "$dir $prior"; then
        agnes_send_alert "[agnes-db-backup] $LABEL | full-restore=FAILED cannot write $FULL_RESTORE_STATE"
        return 1
    fi
    if pg_restore_canary "$dir/agnes-postgres.dump" "$FULL_RESTORE_DB" > "$FULL_RESTORE_LOG" 2>&1; then
        status=OK
    else
        status=FAILED
    fi
    agnes_write_full_restore_state "$status" "$dir" || status=FAILED
    local msg="[agnes-db-backup] $LABEL | full-restore=$status dump=$(basename "$dir")"
    logger -t agnes-db-backup "$msg"
    echo "$msg" >> /var/log/agnes-watchdog.log
    [ "$status" = OK ] && return 0
    agnes_send_alert "$msg — see $FULL_RESTORE_LOG"
    return 1
}

agnes_drop_orphaned_full_restore_db() {
    mkdir -p -m 0750 "$FULL_RESTORE_DIR" || return 0
    flock -n "$FULL_RESTORE_LOCK" docker exec "$POSTGRES_CONTAINER" dropdb -U agnes --force --if-exists "$FULL_RESTORE_DB" >/dev/null 2>&1 || true
}

agnes_full_restore_gate_status() {
    [ "$(agnes_database_backend "$INSTANCE_YAML")" = side_car ] || return 0
    if systemctl is-failed --quiet agnes-db-restore-full.service; then
        echo FAILED
        return 0
    fi
    local state
    state=$(cat "$FULL_RESTORE_STATE" 2>/dev/null)
    case "$state" in
      RUNNING*)
        if state=$(flock -n "$FULL_RESTORE_LOCK" cat "$FULL_RESTORE_STATE" 2>/dev/null); then
            case "$state" in
              RUNNING*|FAILED*) echo FAILED ;;
            esac
        else
            case "$(cat "$FULL_RESTORE_STATE" 2>/dev/null)" in
              FAILED*|*prior=FAILED*) echo FAILED ;;
            esac
        fi
        ;;
      FAILED*) echo FAILED ;;
    esac
    return 0
}

ROOT=/data/backups/system-duckdb
FULL_RESTORE_DIR=/var/lib/agnes-db-backup
FULL_RESTORE_STATE=$FULL_RESTORE_DIR/PG_FULL_RESTORE_STATUS
FULL_RESTORE_LOG=$FULL_RESTORE_DIR/pg-full-restore.log
FULL_RESTORE_LOCK=$FULL_RESTORE_DIR/full-restore.lock

case "$MODE" in
  --apply-schedule) agnes_apply_schedule; exit $? ;;
  --full-restore) agnes_run_full_restore; exit $? ;;
  --daily) ;;
  *) echo "usage: agnes-db-backup.sh [--daily|--full-restore|--apply-schedule]" >&2; exit 2 ;;
esac

TS=$(date -u +%Y%m%d)
RETENTION_DAYS=$(agnes_daily_backup_retention_days "$INSTANCE_YAML" "$STATIC_INSTANCE_YAML")
DEST=$ROOT/$TS
as_app_uid mkdir -p "$DEST"
if agnes_sweep_old_backups "$ROOT" "$TS" "$RETENTION_DAYS"; then
    SWEEP_STATUS=OK
else
    SWEEP_STATUS=FAILED
fi
# A Postgres-backend instance may have no system.duckdb at all — born on
# Postgres, or the frozen post-migration snapshot was retired. Nothing to
# back up is not a failed backup: skip the copy (and the verify below picks
# SKIPPED); the pg_dump + restore-canary half still runs.
DUCKDB_COPY_STATUS=OK
if [ -f /data/state/system.duckdb ]; then
    copy_from_app_container /data/state/system.duckdb "$DEST/system.duckdb" || DUCKDB_COPY_STATUS=FAILED
    if [ -f /data/state/system.duckdb.wal ]; then
        copy_from_app_container /data/state/system.duckdb.wal "$DEST/system.duckdb.wal" || DUCKDB_COPY_STATUS=FAILED
    fi
fi
# Postgres pg_dump + restore-canary — only when the side-car backend is
# active; DuckDB-backend and cloud-backend deployments skip this entirely
# and behave exactly as before. Written into the same $DEST as
# system.duckdb so the retention sweep below covers it for free.
PG_STATUS=""
if pg_backend_active; then
    agnes_drop_orphaned_full_restore_db
    if as_app_uid rm -f "$DEST/pg-verify.log" "$DEST/PG_STATUS" && pg_dump_backup "$DEST" && run_logged_as_app_uid "$DEST/pg-verify.log" pg_quick_check "$DEST/agnes-postgres.dump"; then
        PG_STATUS=OK
    else
        PG_STATUS=FAILED
    fi
    echo "$PG_STATUS $(date -u +%FT%TZ)" | write_as_app_uid "$DEST/PG_STATUS" || PG_STATUS=FAILED
fi

if [ "$DUCKDB_COPY_STATUS" = "FAILED" ]; then
    STATUS=FAILED
    echo "could not copy /data/state/system.duckdb out of the app container" | write_as_app_uid "$DEST/verify.log"
elif [ ! -f "$DEST/system.duckdb" ]; then
    # No source file was copied above. Whether that is legitimate depends on
    # the BACKEND, not on the file's absence alone:
    #
    #  - Postgres side-car active -> nothing to back up on the DuckDB side
    #    (born on Postgres, or the frozen post-migration snapshot retired).
    #    A genuine skip; recorded honestly instead of verifying a file that
    #    does not exist, which would read FAILED and page every run.
    #
    #  - No side-car (DuckDB or cloud backend) -> system.duckdb IS the app
    #    state, so its absence is the catastrophe this unit exists to catch
    #    (a deleted file, a broken mount, an unmounted disk). Calling that
    #    SKIPPED would exit 0 and never fire the webhook, turning the daily
    #    backup alarm off exactly when it matters.
    if pg_backend_active; then
        STATUS=SKIPPED
    else
        STATUS=FAILED
        echo "system.duckdb missing at /data/state/system.duckdb and no Postgres side-car is active" \
            | write_as_app_uid "$DEST/verify.log"
    fi
elif run_logged_as_app_uid "$DEST/verify.log" docker exec agnes-app-1 python /data/backups/agnes-db-verify.py \
        "$DEST/system.duckdb"; then
    STATUS=OK
else
    STATUS=FAILED
fi
echo "$STATUS $(date -u +%FT%TZ)" | write_as_app_uid "$DEST/STATUS" || STATUS=FAILED

if { [ "$STATUS" = "OK" ] || [ "$STATUS" = "SKIPPED" ]; } && { [ -z "$PG_STATUS" ] || [ "$PG_STATUS" = "OK" ]; }; then
    agnes_sweep_old_backups "$ROOT" "$TS" "$((RETENTION_DAYS - 1))" || SWEEP_STATUS=FAILED
fi

if [ -n "$PG_STATUS" ]; then
    MSG="[agnes-db-backup] $LABEL | $TS verify=$STATUS pg=$PG_STATUS size=$(as_app_uid du -sh "$DEST" | cut -f1)"
else
    MSG="[agnes-db-backup] $LABEL | $TS verify=$STATUS size=$(as_app_uid du -sh "$DEST" | cut -f1)"
fi
if [ "$SWEEP_STATUS" = "FAILED" ]; then
    MSG="$MSG sweep=FAILED"
fi
FULL_RESTORE_STATUS=$(agnes_full_restore_gate_status)
if [ "$FULL_RESTORE_STATUS" = "FAILED" ]; then
    MSG="$MSG full-restore=FAILED"
fi
logger -t agnes-db-backup "$MSG"
echo "$MSG" >> /var/log/agnes-watchdog.log
if { [ "$STATUS" = "FAILED" ] || [ "$PG_STATUS" = "FAILED" ] || [ "$SWEEP_STATUS" = "FAILED" ] || [ "$FULL_RESTORE_STATUS" = "FAILED" ]; }; then
    agnes_send_alert "$MSG — see $DEST/verify.log"
fi
# SKIPPED counts as success for the exit code: it is the designed outcome
# for an instance with no DuckDB state, and the systemd unit's failure
# state should mean "a backup that should exist could not be produced".
if [ "$SWEEP_STATUS" = "FAILED" ] || [ "$FULL_RESTORE_STATUS" = "FAILED" ]; then
    exit 1
elif [ -n "$PG_STATUS" ]; then
    { [ "$STATUS" = "OK" ] || [ "$STATUS" = "SKIPPED" ]; } && [ "$PG_STATUS" = "OK" ]
else
    # No side-car: STATUS can only be OK or FAILED here — the branch above
    # never records SKIPPED without an active Postgres backend.
    [ "$STATUS" = "OK" ]
fi
