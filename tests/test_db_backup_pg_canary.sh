#!/usr/bin/env bash
# Integration test for the Postgres pg_dump + restore-canary path added to
# infra/modules/customer-instance/files/agnes-db-backup.sh.
#
# Stubs `docker`, `logger`, and `curl` with fakes on PATH that record every
# invocation to a transcript file, then drives the backup script through
# four scenarios:
#
#   A. DuckDB backend (instance.yaml::database.backend = duckdb) — pg_dump
#      must be skipped entirely; no PG_STATUS file; MSG has no "pg=".
#   B. Side-car backend + container up + everything succeeds — pg_dump,
#      createdb, pg_restore, the sanity psql query, and a final dropdb all
#      run against the expected container with the expected args;
#      PG_STATUS=OK; overall exit 0.
#   C. Side-car backend + container up but the restore-canary's sanity
#      query returns garbage — PG_STATUS=FAILED, webhook fires, overall
#      script exit non-zero even though the DuckDB verify itself succeeds.
#   D. Side-car backend PERSISTED in instance.yaml but the container is NOT
#      actually running (mid-migration / stale state) — must behave exactly
#      like scenario A (container-presence check gates the whole path).
#
# Run with: bash tests/test_db_backup_pg_canary.sh
set -euo pipefail

repo_root=$(cd "$(dirname "$0")/.." && pwd)
script=$repo_root/infra/modules/customer-instance/files/agnes-db-backup.sh

fail() {
    echo "FAIL: $*"
    echo "--- transcript ---"
    cat "$transcript" 2>/dev/null || true
    exit 1
}

# --- Shared fake-bin builder --------------------------------------------
# Args: fake_bin_dir
# Env read by the fakes (set per-scenario before invoking the script):
#   FAKE_PG_CONTAINER_UP=1        docker ps lists agnes-postgres-1
#   FAKE_PG_DUMP_FAIL=1           pg_dump exits non-zero
#   FAKE_CREATEDB_RC=<n>          createdb exit code (default 0)
#   FAKE_PG_RESTORE_RC=<n>        pg_restore exit code (default 0)
#   FAKE_USER_COUNT=<n>           psql sanity-query stdout (default 3)
#   FAKE_PSQL_BAD_OUTPUT=1        psql prints non-numeric garbage instead
#   FAKE_DUCKDB_VERIFY_RC=<n>     agnes-app-1 python verify exit (default 0)
build_fake_bin() {
    local dir=$1
    mkdir -p "$dir"

    cat > "$dir/docker" <<'FAKE'
#!/usr/bin/env bash
echo "docker $*" >> "$TRANSCRIPT"
cmd="$1"; shift || true
case "$cmd" in
    ps)
        if [ "${FAKE_PG_CONTAINER_UP:-0}" = "1" ]; then
            echo "agnes-postgres-1"
        fi
        exit 0
        ;;
    exec)
        # Optional `-i` before the container name (pg_restore stdin feed).
        while [ "${1:-}" = "-i" ] || [ "${1:-}" = "-e" ]; do
            if [ "$1" = "-e" ]; then echo "fake-env ${2%%=*}" >> "$TRANSCRIPT"; shift; fi
            shift
        done
        container="$1"; shift || true
        sub="$1"; shift || true
        case "$sub" in
            pg_dump)
                if [ "${FAKE_PG_DUMP_FAIL:-0}" = "1" ]; then
                    echo "pg_dump: simulated failure" >&2
                    exit 1
                fi
                printf 'FAKE-CUSTOM-FORMAT-DUMP\n'
                if [ "${FAKE_PG_DUMP_BIG:-0}" = "1" ]; then head -c 4000000 /dev/zero; fi
                exit 0
                ;;
            createdb)
                exit "${FAKE_CREATEDB_RC:-0}"
                ;;
            pg_restore)
                case " ${FAKE_PG_RESTORE_LIST_STOPS_EARLY:-0} $* " in
                    " 1 --list ") ;;
                    *) cat >/dev/null ;;
                esac
                if [ -n "${FAKE_RESTORE_WATCH_FILE:-}" ] && [ -f "$FAKE_RESTORE_WATCH_FILE" ] && [ ! -L "$FAKE_RESTORE_WATCH_FILE" ] && [ ! -s "$FAKE_RESTORE_WATCH_FILE" ]; then
                    echo "restore saw the empty log file" >> "$TRANSCRIPT"
                fi
                case " $* " in
                    *" --schema-only -f - "*)
                        printf '%s\n' "SET client_encoding = 'UTF8';"
                        ;;
                    *" --list "*)
                        printf '%s\n' \
                            '3465; 0 16385 TABLE DATA public users agnes' \
                            '3466; 0 16391 TABLE DATA public corpus_files agnes' \
                            '3467; 0 16399 TABLE DATA public corpus_chunks agnes' \
                            '3469; 0 16411 TABLE DATA public corpus_chunk_vectors agnes' \
                            '3468; 0 16407 INDEX public idx_corpus_chunks_text_fts agnes'
                        ;;
                    *" -L "*)
                        if grep -qE 'TABLE DATA public corpus_chunk_vectors ' "$TRANSCRIPT.list" \
                            && ! grep -qE 'TABLE DATA public corpus_chunks ' "$TRANSCRIPT.list"; then
                            echo 'ERROR:  insert or update on table "corpus_chunk_vectors" violates foreign key constraint "corpus_chunk_vectors_chunk_id_fkey"' >&2
                            exit 1
                        fi
                        ;;
                esac
                exit "${FAKE_PG_RESTORE_RC:-0}"
                ;;
            sh)
                cat >> "$TRANSCRIPT.list"
                exit 0
                ;;
            dropdb)
                exit 0
                ;;
            psql)
                case " $* " in
                    *" -d agnes_backup_canary_quick -X "*)
                        skip=" $(sed -n "s/^.set skip '\\(.*\\)'$/\\1/p") "
                        [ "${FAKE_SKIP_LIST_FAIL:-0}" = "1" ] && exit 1
                        mark() { case "$skip" in *" $1 "*) echo +;; *) echo -;; esac; }
                        case "$skip" in *" corpus_files "*) skip="$skip corpus_chunks corpus_chunk_vectors " ;; *" corpus_chunks "*) skip="$skip corpus_chunk_vectors " ;; esac
                        for table in users corpus_files corpus_chunks corpus_chunk_vectors; do
                            printf '%s\n' "$(mark "$table")public $table" "public.$table"
                        done
                        exit 0
                        ;;
                esac
                if [ "${FAKE_PSQL_BAD_OUTPUT:-0}" = "1" ]; then
                    echo "not-a-number"
                else
                    echo "${FAKE_USER_COUNT:-3}"
                fi
                exit 0
                ;;
            python)
                exit "${FAKE_DUCKDB_VERIFY_RC:-0}"
                ;;
            cat)
                exec cat "$@"
                ;;
            *)
                exit 0
                ;;
        esac
        ;;
    *)
        exit 0
        ;;
esac
FAKE
    chmod +x "$dir/docker"

    cat > "$dir/logger" <<'FAKE'
#!/usr/bin/env bash
shift  # -t
shift  # tag
echo "logger: $*" >> "$TRANSCRIPT"
FAKE
    chmod +x "$dir/logger"

    cat > "$dir/curl" <<'FAKE'
#!/usr/bin/env bash
echo "curl $*" >> "$TRANSCRIPT"
echo "curl-called" >> "$CURL_CALLED"
exit 0
FAKE
    chmod +x "$dir/curl"

    cat > "$dir/chown" <<'FAKE'
#!/usr/bin/env bash
echo "chown $*" >> "$TRANSCRIPT"
exit 0
FAKE
    chmod +x "$dir/chown"

    cat > "$dir/systemctl" <<'FAKE'
#!/usr/bin/env bash
echo "systemctl $*" >> "$TRANSCRIPT"
case "$*" in
    *NeedDaemonReload*) echo "${FAKE_NEED_RELOAD:-no}" ;;
    is-failed*) exit "${FAKE_UNIT_NOT_FAILED_RC:-1}" ;;
esac
FAKE
    chmod +x "$dir/systemctl"

    cat > "$dir/systemd-analyze" <<'FAKE'
#!/usr/bin/env bash
[ "$2" != "not a calendar" ]
FAKE
    chmod +x "$dir/systemd-analyze"

    cat > "$dir/setpriv" <<'FAKE'
#!/usr/bin/env bash
while [ "$1" != "--" ]; do shift; done
shift
exec "$@"
FAKE
    chmod +x "$dir/setpriv"

    cat > "$dir/rm" <<'FAKE'
#!/usr/bin/env bash
if [ "${FAKE_RM_FAIL:-0}" = "1" ]; then
    exit 1
fi
exec /bin/rm "$@"
FAKE
    chmod +x "$dir/rm"

    cat > "$dir/find" <<'FAKE'
#!/usr/bin/env bash
if [ "${FAKE_FIND_FAIL:-0}" = "1" ]; then
    echo "find: '$1': Permission denied" >&2
    exit 1
fi
exec /usr/bin/find "$@"
FAKE
    chmod +x "$dir/find"
}

# --- Sandbox builder ------------------------------------------------------
# Args: tmp_dir
# Seeds a fake DuckDB source file + a fake instance.yaml at the paths the
# harness will point the script at via AGNES_DB_BACKUP_* overrides, and the
# ROOT/system.duckdb paths via sed-patched copy of the script (same
# technique as tests/test_state_applier_host_script.sh).
make_sandboxed_script() {
    local tmp=$1
    mkdir -p "$tmp/data/state" "$tmp/data/backups"
    printf 'fake duckdb bytes\n' > "$tmp/data/state/system.duckdb"

    local sandboxed=$tmp/agnes-db-backup.sh
    sed \
        -e "s|/data/state/system.duckdb|$tmp/data/state/system.duckdb|g" \
        -e "s|/data/backups/system-duckdb|$tmp/data/backups/system-duckdb|g" \
        -e "s|/etc/agnes-watchdog.env|$tmp/nonexistent-agnes-watchdog.env|g" \
        -e "s|/opt/agnes/config/instance.yaml|$tmp/static-instance.yaml|g" \
        -e "s|/opt/agnes/.env|$tmp/nonexistent-opt-agnes.env|g" \
        -e "s|/var/log/agnes-watchdog.log|$tmp/agnes-watchdog.log|g" \
        -e "s|/etc/systemd/system|$tmp/systemd|g" \
        -e "s|/var/lib/agnes-db-backup|$tmp/host-state|g" \
        "$script" > "$sandboxed"
    chmod +x "$sandboxed"
    echo "$sandboxed"
}

run_scenario() {
    local name=$1
    tmp=$(mktemp -d)
    transcript=$tmp/transcript.log
    curl_called_file=$tmp/curl_called
    : > "$transcript"
    : > "$curl_called_file"

    sandboxed=$(make_sandboxed_script "$tmp")
    fake_bin=$tmp/bin
    build_fake_bin "$fake_bin"

    instance_yaml=$tmp/instance.yaml

    echo "--- scenario $name ---"
}

# =====================================================================
# Scenario A: DuckDB backend — pg_dump must be skipped entirely.
# =====================================================================
run_scenario A
cat > "$instance_yaml" <<'YAML'
database:
  backend: duckdb
YAML

TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    AGNES_DB_BACKUP_INSTANCE_YAML="$instance_yaml" \
    AGNES_DB_BACKUP_POSTGRES_CONTAINER="agnes-postgres-1" \
    WEBHOOK_URL="" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" || fail "A: script exited non-zero on a healthy DuckDB-only run"

grep -q "pg_dump" "$transcript" && fail "A: pg_dump must not run for DuckDB backend"
[ -f "$tmp/data/backups/system-duckdb/$(date -u +%Y%m%d)/PG_STATUS" ] \
    && fail "A: PG_STATUS file must not exist for DuckDB backend"
echo "OK: A — DuckDB backend skips pg_dump entirely"
rm -rf "$tmp"

# =====================================================================
# Scenario B: side-car backend, container up, everything succeeds.
# =====================================================================
run_scenario B
cat > "$instance_yaml" <<'YAML'
database:
  backend: side_car
YAML

TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    AGNES_DB_BACKUP_INSTANCE_YAML="$instance_yaml" \
    AGNES_DB_BACKUP_POSTGRES_CONTAINER="agnes-postgres-1" \
    FAKE_PG_CONTAINER_UP=1 \
    WEBHOOK_URL="" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" || fail "B: script exited non-zero on a fully healthy side-car run"

grep -qF "docker exec agnes-postgres-1 pg_dump -U agnes -F c agnes" "$transcript" \
    || fail "B: expected pg_dump invocation with -U agnes -F c agnes against agnes-postgres-1"
grep -qF "docker exec agnes-postgres-1 createdb -U agnes agnes_backup_canary_quick" "$transcript" \
    || fail "B: expected createdb of the scratch canary DB"
grep -qF "docker exec -i agnes-postgres-1 pg_restore -U agnes -d agnes_backup_canary_quick --no-owner -L /tmp/agnes-quick-check.list" "$transcript" \
    || fail "B: expected a partial pg_restore into the scratch quick-check DB"
grep -qF "docker exec -i agnes-postgres-1 pg_restore -f /dev/null" "$transcript" \
    || fail "B: expected the whole dump to be read"
grep -qF 'TABLE DATA public users' "$transcript.list" || fail "B: users rows must stay in the restore list"
grep -qF 'TABLE DATA public corpus_chunks ' "$transcript.list" && fail "B: corpus_chunks rows must be skipped by default"
grep -qF 'TABLE DATA public corpus_chunk_vectors' "$transcript.list" && fail "B: rows of a table that references a skipped table must be skipped"
grep -qF 'TABLE DATA public corpus_files' "$transcript.list" || fail "B: rows of a table a skipped table references must stay"
grep -qF "docker exec -i -e PGCLIENTENCODING=UTF8 -e PGOPTIONS=-c search_path=pg_catalog agnes-postgres-1 psql -U agnes -d agnes_backup_canary_quick -X" "$transcript" \
    || fail "B: the schema query must use the dump's encoding and only the system catalog's functions"
grep -qF "docker exec -i agnes-postgres-1 pg_restore -U agnes -d agnes_backup_canary_quick --no-owner --schema-only" "$transcript" \
    || fail "B: the tables to skip must come from the dump's schema restored without rows"
schema_events=$(grep -E 'agnes_backup_canary_quick' "$transcript" | grep -E 'dropdb|createdb|pg_restore|psql' | sed -E 's/^docker exec (-i |-e PGOPTIONS=-c [^ ]+ |-e [^ ]+ )*agnes-postgres-1 ([a-z_]+) .*(--schema-only|-L).*/\2 \3/; s/^docker exec (-i |-e PGOPTIONS=-c [^ ]+ |-e [^ ]+ )*agnes-postgres-1 ([a-z_]+) .*/\2/' | head -9 | paste -sd, -)
[ "$schema_events" = "dropdb,createdb,pg_restore --schema-only,psql,dropdb,dropdb,createdb,pg_restore -L,psql" ] \
    || fail "B: the scratch database must take the schema, answer the query and be dropped before the partial restore (got: $schema_events)"
grep -qF 'INDEX public idx_corpus_chunks_text_fts' "$transcript.list" || fail "B: indexes must stay in the restore list"
grep -qF "docker exec agnes-postgres-1 psql -U agnes -d agnes_backup_canary_quick -tAc SELECT count(*) FROM users;" "$transcript" \
    || fail "B: expected the trivial sanity query against the canary DB"
[ "$(grep -cF "docker exec agnes-postgres-1 dropdb -U agnes --force --if-exists agnes_backup_canary_quick" "$transcript")" -ge 2 ] \
    || fail "B: expected the scratch canary DB to be force-dropped before the restore and after it"

dated_dest="$tmp/data/backups/system-duckdb/$(date -u +%Y%m%d)"
[ -f "$dated_dest/PG_STATUS" ] || fail "B: PG_STATUS file missing"
grep -q '^OK ' "$dated_dest/PG_STATUS" || fail "B: PG_STATUS must read OK (got: $(cat "$dated_dest/PG_STATUS"))"
[ -f "$dated_dest/agnes-postgres.dump" ] || fail "B: agnes-postgres.dump artifact missing"
grep -q "curl-called" "$curl_called_file" && fail "B: webhook must not fire on a healthy run"
echo "OK: B — side-car backend runs pg_dump + restore-canary end to end, PG_STATUS=OK"
rm -rf "$tmp"

# =====================================================================
# Scenario C: side-car backend, restore succeeds but the sanity query
# returns garbage — canary must fail and alert, even though the DuckDB
# verify itself is healthy.
# =====================================================================
run_scenario C
cat > "$instance_yaml" <<'YAML'
database:
  backend: side_car
YAML

TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    AGNES_DB_BACKUP_INSTANCE_YAML="$instance_yaml" \
    AGNES_DB_BACKUP_POSTGRES_CONTAINER="agnes-postgres-1" \
    FAKE_PG_CONTAINER_UP=1 \
    FAKE_PSQL_BAD_OUTPUT=1 \
    FAKE_DUCKDB_VERIFY_RC=0 \
    WEBHOOK_URL="https://example.invalid/webhook" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" && fail "C: script must exit non-zero when the pg canary fails"

dated_dest="$tmp/data/backups/system-duckdb/$(date -u +%Y%m%d)"
grep -q '^FAILED ' "$dated_dest/PG_STATUS" || fail "C: PG_STATUS must read FAILED (got: $(cat "$dated_dest/PG_STATUS" 2>/dev/null)"
grep -q '^OK ' "$dated_dest/STATUS" || fail "C: DuckDB STATUS should still be OK — the canary is independent"
grep -q "curl-called" "$curl_called_file" || fail "C: webhook must fire when the pg canary fails"
grep -q "pg=FAILED" "$tmp/agnes-watchdog.log" || fail "C: log line must include pg=FAILED"
echo "OK: C — failed restore-canary sanity query fails the run and alerts"
rm -rf "$tmp"

# =====================================================================
# Scenario D: instance.yaml says side_car but the container isn't
# actually running — must behave exactly like the DuckDB-only case.
# =====================================================================
run_scenario D
cat > "$instance_yaml" <<'YAML'
database:
  backend: side_car
YAML

TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    AGNES_DB_BACKUP_INSTANCE_YAML="$instance_yaml" \
    AGNES_DB_BACKUP_POSTGRES_CONTAINER="agnes-postgres-1" \
    FAKE_PG_CONTAINER_UP=0 \
    WEBHOOK_URL="" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" || fail "D: script exited non-zero when the side-car container isn't up"

grep -q "pg_dump" "$transcript" && fail "D: pg_dump must not run when the postgres container isn't up"
[ -f "$tmp/data/backups/system-duckdb/$(date -u +%Y%m%d)/PG_STATUS" ] \
    && fail "D: PG_STATUS file must not exist when the container presence check fails"
echo "OK: D — persisted side_car backend with no running container skips pg_dump (container-presence gate)"
rm -rf "$tmp"

run_scenario P
cat > "$instance_yaml" <<'YAML'
database:
  backend: side_car
YAML
dated_dest="$tmp/data/backups/system-duckdb/$(date -u +%Y%m%d)"
mkdir -p "$dated_dest"
printf 'host file\n' > "$tmp/victim"
for name in STATUS PG_STATUS verify.log pg-verify.log pg-backup.log agnes-postgres.dump; do
    ln -s "$tmp/victim" "$dated_dest/$name"
    ln -s "$tmp/victim" "$dated_dest/$name.partial"
done

TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    AGNES_DB_BACKUP_INSTANCE_YAML="$instance_yaml" \
    AGNES_DB_BACKUP_POSTGRES_CONTAINER="agnes-postgres-1" \
    FAKE_PG_CONTAINER_UP=1 \
    FAKE_RESTORE_WATCH_FILE="$dated_dest/pg-verify.log" \
    WEBHOOK_URL="" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" || fail "P: script exited non-zero with planted links"

grep -qF "restore saw the empty log file" "$transcript" \
    || fail "P: pg-verify.log must exist while the restore runs, Cuesta's release gate reads it"

[ "$(cat "$tmp/victim")" = "host file" ] || fail "P: a planted link was written through"
for name in STATUS PG_STATUS verify.log pg-verify.log pg-backup.log agnes-postgres.dump; do
    [ -L "$dated_dest/$name" ] && fail "P: $name is still a link"
done
grep -q '^OK ' "$dated_dest/STATUS" || fail "P: STATUS must read OK"
grep -q '^chown ' "$transcript" && fail "P: the job must not chown the backup tree"
echo "OK: P — planted links are replaced and nothing is chowned"
rm -rf "$tmp"

# =====================================================================
# Scenario E: side-car backend with NO system.duckdb at all — a PG-native
# instance (born on Postgres) or one whose frozen post-migration snapshot
# was retired. The DuckDB half must SKIP (not FAIL): STATUS=SKIPPED, no
# webhook, exit 0 — while the pg_dump + restore-canary half still runs.
# =====================================================================
run_scenario E
cat > "$instance_yaml" <<'YAML'
database:
  backend: side_car
YAML
rm "$tmp/data/state/system.duckdb"

TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    AGNES_DB_BACKUP_INSTANCE_YAML="$instance_yaml" \
    AGNES_DB_BACKUP_POSTGRES_CONTAINER="agnes-postgres-1" \
    FAKE_PG_CONTAINER_UP=1 \
    WEBHOOK_URL="https://example.invalid/webhook" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" || fail "E: script must exit 0 when there is no system.duckdb to back up"

dated_dest="$tmp/data/backups/system-duckdb/$(date -u +%Y%m%d)"
grep -q '^SKIPPED ' "$dated_dest/STATUS" || fail "E: STATUS must read SKIPPED (got: $(cat "$dated_dest/STATUS" 2>/dev/null))"
grep -q '^OK ' "$dated_dest/PG_STATUS" || fail "E: pg half must still run and pass (got: $(cat "$dated_dest/PG_STATUS" 2>/dev/null))"
grep -qF "docker exec agnes-postgres-1 pg_dump -U agnes -F c agnes" "$transcript" \
    || fail "E: pg_dump must still run without a DuckDB file"
grep -q "docker exec agnes-app-1 python" "$transcript" \
    && fail "E: the DuckDB verify must not run against a file that does not exist"
grep -q "curl-called" "$curl_called_file" && fail "E: a skipped DuckDB half must not alert"
grep -q "verify=SKIPPED" "$tmp/agnes-watchdog.log" || fail "E: log line must say verify=SKIPPED"
echo "OK: E — missing system.duckdb skips the DuckDB half cleanly while the pg canary still runs"
rm -rf "$tmp"

# =====================================================================
# Scenario F: NO system.duckdb and NO Postgres side-car — a DuckDB-backend
# instance whose state file has vanished (deleted, broken mount, disk not
# mounted). This is the catastrophe the unit exists to catch, so it must
# NOT be reported as a skip: STATUS=FAILED, the webhook fires, exit
# non-zero. Scenario E's skip is legitimate only BECAUSE Postgres holds
# the state instead; without a side-car there is no such second copy.
# =====================================================================
run_scenario F
cat > "$instance_yaml" <<'YAML'
database:
  backend: duckdb
YAML
rm "$tmp/data/state/system.duckdb"

TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
    AGNES_DB_BACKUP_INSTANCE_YAML="$instance_yaml" \
    AGNES_DB_BACKUP_POSTGRES_CONTAINER="agnes-postgres-1" \
    WEBHOOK_URL="https://example.invalid/webhook" \
    PATH="$fake_bin:$PATH" \
    bash "$sandboxed" && fail "F: a DuckDB-backend instance with no system.duckdb must exit non-zero"

dated_dest="$tmp/data/backups/system-duckdb/$(date -u +%Y%m%d)"
grep -q '^FAILED ' "$dated_dest/STATUS" \
    || fail "F: STATUS must read FAILED, not SKIPPED (got: $(cat "$dated_dest/STATUS" 2>/dev/null))"
[ -f "$dated_dest/PG_STATUS" ] && fail "F: no side-car, so there must be no PG_STATUS"
grep -q "curl-called" "$curl_called_file" \
    || fail "F: losing the only copy of the app state must alert"
echo "OK: F — a vanished system.duckdb on a DuckDB-backend instance still FAILS and alerts"
rm -rf "$tmp"

retention_run() {
    local label=$1 overlay=$2 static=$3
    shift 3
    run_scenario "$label"
    printf 'database:\n  backend: %s\n%s' "${RETENTION_BACKEND:-duckdb}" "$overlay" > "$instance_yaml"
    [ -n "$static" ] && printf '%s' "$static" > "$tmp/static-instance.yaml"
    local d
    for d in "$@"; do
        mkdir -p "$tmp/data/backups/system-duckdb/$d"
    done
    TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
        AGNES_DB_BACKUP_INSTANCE_YAML="$instance_yaml" \
        AGNES_DB_BACKUP_POSTGRES_CONTAINER="agnes-postgres-1" \
        WEBHOOK_URL="https://example.invalid/webhook" \
        PATH="$fake_bin:$PATH" \
        bash "$sandboxed"
}

remaining_backups() {
    find "$tmp/data/backups/system-duckdb" -mindepth 1 -maxdepth 1 -type d -printf '%f\n' | sort | tr '\n' ' '
}

today=$(date -u +%Y%m%d)

retention_run G $'retention:\n  daily_backups_days: 1\n' "" 20000101 20000102 20000103 \
    || fail "G: script exited non-zero on a healthy run"
[ "$(remaining_backups)" = "$today " ] \
    || fail "G: limit 1 must keep only today's backup (got: $(remaining_backups))"
echo "OK: G — daily_backups_days=1 keeps exactly one backup, today's"
rm -rf "$tmp"

retention_run H $'retention:\n  daily_backups_days: 3\n' "" 20000101 20000102 20000103 20000104 \
    || fail "H: script exited non-zero on a healthy run"
[ "$(remaining_backups)" = "20000103 20000104 $today " ] \
    || fail "H: limit 3 must keep today plus the two newest (got: $(remaining_backups))"
echo "OK: H — daily_backups_days=3 keeps three backups, today's included"
rm -rf "$tmp"

retention_run I "" "" 20000101 20000102 20000103 20000104 20000105 20000106 20000107 20000108 20000109 \
    || fail "I: script exited non-zero on a healthy run"
[ "$(remaining_backups)" = "20000103 20000104 20000105 20000106 20000107 20000108 20000109 $today " ] \
    || fail "I: no key must keep eight backups, as -mtime +7 did (got: $(remaining_backups))"
echo "OK: I — no retention key keeps eight backups, today's included"
rm -rf "$tmp"

retention_run J "" $'retention:\n  daily_backups_days: 2\n' 20000101 20000102 \
    || fail "J: script exited non-zero on a healthy run"
[ "$(remaining_backups)" = "20000102 $today " ] \
    || fail "J: a key set only in the static config must apply (got: $(remaining_backups))"
echo "OK: J — the static config/instance.yaml is read when the overlay has no key"
rm -rf "$tmp"

retention_run K $'retention:\n  daily_backups_days: 3\n' $'retention:\n  daily_backups_days: 1\n' 20000101 20000102 \
    || fail "K: script exited non-zero on a healthy run"
[ "$(remaining_backups)" = "20000101 20000102 $today " ] \
    || fail "K: the overlay must win over the static config (got: $(remaining_backups))"
echo "OK: K — the overlay wins over the static config"
rm -rf "$tmp"

FAKE_RM_FAIL=1 retention_run L $'retention:\n  daily_backups_days: 1\n' "" 20000101 \
    && fail "L: a failed sweep must exit non-zero"
grep -q "curl-called" "$curl_called_file" || fail "L: a failed sweep must alert"
grep -q "sweep=FAILED" "$tmp/agnes-watchdog.log" || fail "L: log line must include sweep=FAILED"
grep -q '^OK ' "$tmp/data/backups/system-duckdb/$today/STATUS" \
    || fail "L: the backup and its verify must still run after a failed sweep"
echo "OK: L — a failed sweep alerts and fails the unit without skipping the backup"
rm -rf "$tmp"

RETENTION_BACKEND=side_car FAKE_PG_CONTAINER_UP=1 FAKE_PG_DUMP_FAIL=1 \
    retention_run M $'retention:\n  daily_backups_days: 1\n' "" 20000101 20000102 \
    && fail "M: a failed pg_dump must exit non-zero"
[ "$(remaining_backups)" = "20000102 $today " ] \
    || fail "M: a failed dump must keep the newest previous backup (got: $(remaining_backups))"
echo "OK: M — limit 1 with a failed dump keeps yesterday's backup"
rm -rf "$tmp"

RETENTION_BACKEND=side_car FAKE_PG_CONTAINER_UP=1 \
    retention_run N $'retention:\n  daily_backups_days: 1\n' "" 20000101 20000102 \
    || fail "N: script exited non-zero on a healthy side-car run"
[ "$(remaining_backups)" = "$today " ] \
    || fail "N: a verified dump at limit 1 must leave only today's backup (got: $(remaining_backups))"
echo "OK: N — limit 1 with a verified dump keeps only today's backup"
rm -rf "$tmp"

FAKE_FIND_FAIL=1 retention_run O $'retention:\n  daily_backups_days: 1\n' "" 20000101 \
    && fail "O: an unreadable backup root must exit non-zero"
grep -q "curl-called" "$curl_called_file" || fail "O: a failed listing must alert"
grep -q "sweep=FAILED" "$tmp/agnes-watchdog.log" || fail "O: log line must include sweep=FAILED"
[ -d "$tmp/data/backups/system-duckdb/20000101" ] || fail "O: nothing may be deleted when the listing fails"
echo "OK: O — an unreadable backup root fails the sweep and alerts"
rm -rf "$tmp"

full_restore_run() {
    TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
        AGNES_DB_BACKUP_INSTANCE_YAML="$instance_yaml" \
        AGNES_DB_BACKUP_POSTGRES_CONTAINER="agnes-postgres-1" \
        FAKE_PG_CONTAINER_UP=1 \
        WEBHOOK_URL="https://example.invalid/webhook" \
        PATH="$fake_bin:$PATH" \
        bash "$sandboxed" "$@"
}

run_scenario P
printf 'database:\n  backend: side_car\n' > "$instance_yaml"
root=$tmp/data/backups/system-duckdb
mkdir -p "$root/20000101" "$root/20000102"
echo dump > "$root/20000101/agnes-postgres.dump"; echo "OK 2000-01-01T00:00:00Z" > "$root/20000101/PG_STATUS"
echo dump > "$root/20000102/agnes-postgres.dump"; echo "FAILED 2000-01-02T00:00:00Z" > "$root/20000102/PG_STATUS"
full_restore_run --full-restore || fail "P: a healthy full restore must exit 0"
grep -qF "pg_restore -U agnes -d agnes_backup_canary --no-owner" "$transcript" || fail "P: expected a complete restore"
grep -qF -- "-L " "$transcript" && fail "P: a full restore must not use a filtered list"
grep -q '^OK .*20000101$' "$tmp/host-state/PG_FULL_RESTORE_STATUS" || fail "P: expected the newest verified dump to be restored"
echo "OK: P — a full restore uses the newest verified dump completely"

run_scenario Q
printf 'database:\n  backend: side_car\n' > "$instance_yaml"
root=$tmp/data/backups/system-duckdb
mkdir -p "$root/20000101"
echo dump > "$root/20000101/agnes-postgres.dump"; echo "OK 2000-01-01T00:00:00Z" > "$root/20000101/PG_STATUS"
if FAKE_PG_RESTORE_RC=1 full_restore_run --full-restore; then fail "Q: a failed full restore must exit non-zero"; fi
grep -q "curl-called" "$curl_called_file" || fail "Q: a failed full restore must alert"
: > "$curl_called_file"
if full_restore_run; then fail "Q: the daily job must fail while the last full restore is failed"; fi
grep -q "curl-called" "$curl_called_file" || fail "Q: the daily job must keep alerting"
[ -f "$root/$(date -u +%Y%m%d)/STATUS" ] || fail "Q: the daily backup must still complete"
echo "OK: Q — a failed full restore alerts and fails the daily job until a later one passes"

run_scenario R
printf 'backup:\n  full_restore_schedule: "Sat 22:00:00"\n' > "$instance_yaml"
FAKE_NEED_RELOAD=yes full_restore_run --apply-schedule || fail "R: applying the schedule must exit 0"
grep -qxF "OnCalendar=Sat 22:00:00" "$tmp/systemd/agnes-db-restore-full.timer.d/schedule.conf" || fail "R: expected the configured schedule"
grep -qxF "OnCalendar=*-*-* 03:17:00" "$tmp/systemd/agnes-db-backup.timer.d/schedule.conf" || fail "R: expected the default daily schedule"
grep -qF "systemctl daemon-reload" "$transcript" || fail "R: a pending change must reload systemd"
: > "$transcript"
full_restore_run --apply-schedule || fail "R: a second apply must exit 0"
grep -qF "systemctl daemon-reload" "$transcript" && fail "R: nothing pending must not reload systemd"
printf 'backup:\n  full_restore_schedule: "not a calendar"\n' > "$instance_yaml"
full_restore_run --apply-schedule && fail "R: an invalid schedule must fail the unit so monitoring sees it"
grep -qxF "OnCalendar=Sun 19:00:00" "$tmp/systemd/agnes-db-restore-full.timer.d/schedule.conf" || fail "R: an invalid schedule must fall back to the default"
echo "OK: R — schedules reach the timers, and an invalid one falls back to the default"

run_scenario S
printf 'database:\n  backend: side_car\n' > "$instance_yaml"
mkdir -p "$tmp/host-state"
echo "RUNNING 2000-01-01T00:00:00Z x" > "$tmp/host-state/PG_FULL_RESTORE_STATUS"
if full_restore_run; then fail "S: an interrupted full restore must fail the daily job"; fi
: > "$transcript"
flock -o "$tmp/host-state/full-restore.lock" sleep 10 &
lock_holder=$!
sleep 1
full_restore_run || fail "S: a running full restore must not fail the daily job"
grep -qxF "docker exec agnes-postgres-1 dropdb -U agnes --force --if-exists agnes_backup_canary" "$transcript" && fail "S: a running full restore keeps its scratch database"
echo "RUNNING 2000-01-01T00:00:00Z x prior=FAILED" > "$tmp/host-state/PG_FULL_RESTORE_STATUS"
if full_restore_run; then fail "S: a retry in progress must keep an unresolved failure"; fi
echo "RUNNING 2000-01-01T00:00:00Z x" > "$tmp/host-state/PG_FULL_RESTORE_STATUS"
kill "$lock_holder" 2>/dev/null || true
wait "$lock_holder" 2>/dev/null || true
: > "$transcript"
if full_restore_run; then fail "S: an abandoned run must fail the daily job"; fi
grep -qxF "docker exec agnes-postgres-1 dropdb -U agnes --force --if-exists agnes_backup_canary" "$transcript" || fail "S: an abandoned run's scratch database must be dropped"
echo "FAILED 2000-01-01T00:00:00Z x" > "$tmp/host-state/PG_FULL_RESTORE_STATUS"
printf 'database:\n  backend: duckdb\n' > "$instance_yaml"
FAKE_PG_CONTAINER_UP=0 full_restore_run || fail "S: a failure from before a backend change must not fail the daily job"
run_scenario T
printf 'database:\n  backend: side_car\n' > "$instance_yaml"
mkdir -p "$tmp/host-state"
echo "FAILED 2000-01-01T00:00:00Z x" > "$tmp/host-state/PG_FULL_RESTORE_STATUS"
full_restore_run --full-restore || fail "T: no verified dump must skip without failing"
grep -q '^FAILED ' "$tmp/host-state/PG_FULL_RESTORE_STATUS" || fail "T: a skip must not clear an earlier failure"
run_scenario U
printf 'database:\n  backend: side_car\n' > "$instance_yaml"
if FAKE_UNIT_NOT_FAILED_RC=0 full_restore_run; then fail "U: a failed full-restore unit must fail the daily job"; fi
printf 'database:\n  backend: side_car\nbackup:\n  quick_check_skip_table_data: "none,,none"\n' > "$instance_yaml"
rm -f "$transcript.list"
full_restore_run || fail "U: a repeated separator must not fail the run"
grep -qF 'TABLE DATA public corpus_chunks' "$transcript.list" || fail "U: a repeated separator must not fall back to the default"
echo "OK: U — a failed unit fails the gate, and table lists parse like the API"

run_scenario V
printf 'database:\n  backend: side_car\n' > "$instance_yaml"
(
    trap '' PIPE
    TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
        AGNES_DB_BACKUP_INSTANCE_YAML="$instance_yaml" \
        AGNES_DB_BACKUP_POSTGRES_CONTAINER="agnes-postgres-1" \
        FAKE_PG_CONTAINER_UP=1 FAKE_PG_DUMP_BIG=1 FAKE_PG_RESTORE_LIST_STOPS_EARLY=1 \
        WEBHOOK_URL="" \
        PATH="$fake_bin:$PATH" \
        bash "$sandboxed"
) || fail "V: pg_restore --list stopping early under an ignored SIGPIPE must not fail the run"
grep -q '^OK ' "$tmp"/data/backups/system-duckdb/*/PG_STATUS || fail "V: PG_STATUS must be OK"
echo "OK: V — an early pg_restore exit passes when systemd ignores SIGPIPE"

run_scenario W
quick_check_run() {
    rm -f "$transcript.list"
    TRANSCRIPT="$transcript" CURL_CALLED="$curl_called_file" \
        AGNES_DB_BACKUP_INSTANCE_YAML="$instance_yaml" \
        AGNES_DB_BACKUP_POSTGRES_CONTAINER="agnes-postgres-1" \
        FAKE_PG_CONTAINER_UP=1 \
        WEBHOOK_URL="" \
        PATH="$fake_bin:$PATH" \
        bash "$sandboxed"
}
printf 'database:\n  backend: side_car\nbackup:\n  quick_check_skip_table_data: corpus_chunks\n' > "$instance_yaml"
quick_check_run || fail "W: an override that names only the parent table must still pass"
grep -qF 'TABLE DATA public corpus_chunk_vectors' "$transcript.list" && fail "W: the override must also skip the rows of tables that reference it"
[ "$(sed -n '/^quick check skips the rows of:$/,$p' "$tmp"/data/backups/system-duckdb/*/pg-verify.log | tail -n +2)" = $'public.corpus_chunk_vectors\npublic.corpus_chunks' ] \
    || fail "W: pg-verify.log must name every table whose rows were skipped"
printf 'database:\n  backend: side_car\nbackup:\n  quick_check_skip_table_data: corpus_files\n' > "$instance_yaml"
quick_check_run || fail "W: skipping a grandparent table must pass"
grep -qE 'TABLE DATA public corpus_(files|chunks|chunk_vectors) ' "$transcript.list" && fail "W: tables that reference a skipped table through other tables must be skipped"
grep -qF 'TABLE DATA public users' "$transcript.list" || fail "W: unrelated tables must stay"
if FAKE_SKIP_LIST_FAIL=1 quick_check_run; then fail "W: a dump whose foreign keys cannot be read must fail the check"; fi
grep -q '^FAILED ' "$tmp"/data/backups/system-duckdb/*/PG_STATUS || fail "W: PG_STATUS must be FAILED when the foreign keys cannot be read"
echo "OK: W — the quick check also skips tables that reference a skipped table"

echo "OK: T — a skip keeps an unresolved failure"

echo "OK: S — an interrupted restore fails the gate, a running one or an old backend does not"


echo "OK"
