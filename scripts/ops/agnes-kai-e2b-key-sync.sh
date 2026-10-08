#!/bin/bash
set -euo pipefail

MODE="${1:-}"
shift || true
AGNES_DIR="${AGNES_DIR:-/opt/agnes}"
KAI_ENV_FILE="${KAI_ENV_FILE:-$AGNES_DIR/kai-agent/.env}"
BEGIN_MARK="# BEGIN agnes-vault-e2b-key"
END_MARK="# END agnes-vault-e2b-key"

say() { echo "agnes-kai-e2b-key-sync: $*" >&2; }
env_get() { grep -m1 -E "^$1=" "$AGNES_DIR/.env" 2>/dev/null | cut -d= -f2- | sed -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//" || true; }

cd "$AGNES_DIR"
COMPOSE_FILE="${COMPOSE_FILE:-$(env_get COMPOSE_FILE)}"
export COMPOSE_FILE
dc() { docker compose "$@"; }
PENDING_TMP=""
trap '[ -z "$PENDING_TMP" ] || rm -f "$PENDING_TMP"' EXIT

resolve_api_services() {
    local running candidate
    API_SERVICES=()
    running=$(dc "$@" ps --services --status running 2>/dev/null) || return 1
    for candidate in app api1 api2; do
        if grep -qx "$candidate" <<<"$running"; then
            API_SERVICES+=("$candidate")
        fi
    done
    [ "${#API_SERVICES[@]}" -gt 0 ]
}

on_any_api() {
    local reader="$1"
    shift
    for API_SERVICE in "${API_SERVICES[@]+"${API_SERVICES[@]}"}"; do
        "$reader" "$@" && return 0
    done
    return 1
}

read_key() {
    local out rc=0
    out=$(dc "$@" exec -T "$API_SERVICE" python -m scripts.kai_e2b_key get) || rc=$?
    if [ "$rc" -eq 3 ]; then KEY=""; return 0; fi
    if [ "$rc" -ne 0 ]; then return 1; fi
    if ! [[ "$out" =~ ^e2b_[A-Za-z0-9]+$ ]]; then
        say "the vault holds a malformed E2B key; ignoring it"
        return 1
    fi
    KEY="$out"
}

read_domain() {
    local out rc=0
    out=$(dc "$@" exec -T "$API_SERVICE" python -m scripts.kai_e2b_key domain) || rc=$?
    if [ "$rc" -eq 3 ]; then DOMAIN=""; return 0; fi
    if [ "$rc" -ne 0 ]; then return 1; fi
    case "$out" in
        e2b.dev|e2b-juliett.dev) DOMAIN="$out" ;;
        *)
            say "the instance config holds an E2B domain that is not an E2B endpoint; ignoring it"
            return 1
            ;;
    esac
}

write_block() {
    local tmp
    tmp=$(mktemp "$KAI_ENV_FILE.XXXXXX")
    PENDING_TMP="$tmp"
    chmod 600 "$tmp"
    if [ -f "$KAI_ENV_FILE" ]; then
        awk -v b="$BEGIN_MARK" -v e="$END_MARK" '$0==b{s=1;next} $0==e{s=0;next} !s' "$KAI_ENV_FILE" > "$tmp"
    fi
    {
        printf '%s\n' "$BEGIN_MARK"
        if [ -n "$KEY" ]; then
            printf 'E2B_API_KEY=%s\n' "$KEY"
        else
            printf 'E2B_API_KEY=not-configured\n'
        fi
        if [ -n "$DOMAIN" ]; then
            printf 'E2B_DOMAIN=%s\n' "$DOMAIN"
        fi
        printf '%s\n' "$END_MARK"
    } >> "$tmp"
    mv "$tmp" "$KAI_ENV_FILE"
    PENDING_TMP=""
}

engine_sandbox_backend_is_docker() {
    local value
    value=$(awk -v b="$BEGIN_MARK" -v e="$END_MARK" '$0==b{s=1;next} $0==e{s=0;next} !s && /^SANDBOX_BACKEND_DEFAULT=/{v=substr($0,index($0,"=")+1)} END{print v}' "$KAI_ENV_FILE" 2>/dev/null | sed -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//")
    [ "$value" = "keboola" ]
}

build_template() {
    [ -n "$KEY" ] || return 0
    if engine_sandbox_backend_is_docker; then
        return 0
    fi
    say "building the E2B sandbox template (takes a few minutes)"
    dc "$@" run --rm --no-deps -T -w /app/apps/kai-agent kai-agent npm run e2b:build:prod >/dev/null 2>&1
}

KEY=""
DOMAIN=""
API_SERVICE=""
API_SERVICES=()
case "$MODE" in
    boot)
        resolve_api_services "$@" || say "WARN: no running API service found"
        if ! on_any_api read_key "$@"; then
            KEY=""
            say "WARN: could not read the E2B key from the vault; the engine starts without E2B"
        fi
        if ! on_any_api read_domain "$@"; then
            DOMAIN=""
            say "WARN: could not read the E2B domain; the engine starts with the deployment's E2B_DOMAIN, if any"
        fi
        write_block
        ;;
    apply)
        if ! resolve_api_services "$@"; then
            say "no running API service (app, api1 or api2) found; nothing changed"
            exit 1
        fi
        if ! on_any_api read_key "$@"; then
            say "could not read the E2B key from the vault; nothing changed"
            exit 1
        fi
        if ! on_any_api read_domain "$@"; then
            say "could not read the E2B domain; nothing changed"
            exit 1
        fi
        write_block
        if ! build_template "$@"; then
            say "the E2B sandbox template build failed; the engine was not recreated — fix the cause and run apply again"
            exit 1
        fi
        dc "$@" up -d --no-deps --force-recreate kai-agent >/dev/null 2>&1 || { say "kai-agent failed to recreate"; exit 1; }
        if [ -n "$KEY" ]; then say "applied: the engine runs with the vault's E2B key"; else say "applied: no E2B key; the engine runs with a placeholder and E2B sandbox turns fail until a key is entered"; fi
        ;;
    *)
        say "usage: agnes-kai-e2b-key-sync.sh boot|apply [compose-arg ...]"
        exit 64
        ;;
esac
