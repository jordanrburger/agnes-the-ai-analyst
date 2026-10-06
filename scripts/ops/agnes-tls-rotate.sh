#!/bin/bash
# Deployed to /usr/local/bin/agnes-tls-rotate.sh on the VM by the infra
# repo startup.sh. A systemd timer fires it daily.
#
# Corp security rotates certs at stable URLs (TLS_FULLCHAIN_URL,
# TLS_PRIVKEY_URL in /opt/agnes/.env). This script refetches, compares
# sha via cmp, atomically replaces changed files, and sends SIGUSR1 to
# caddy for a zero-downtime reload. No-op when cert has not moved.
#
# TLS_PRIVKEY_URL is optional — leave empty when the key is provisioned
# once per VM (e.g. from Secret Manager at boot) and reused across
# cert rotations.
#
# Self-signed fallback: when TLS_FULLCHAIN_URL returns no data (security
# dept hasn't published the real cert yet) AND no fullchain.pem exists
# on disk, generate a 30-day self-signed cert against the same privkey.
# Because Security signs the eventual real cert against the CSR
# produced from this same key, the key never changes — the rotate tick
# after publication just swaps the fullchain file, SIGUSR1-reloads
# Caddy, and clients start seeing the real chain with zero downtime.
# Browsers see a self-signed warning in the meantime — acceptable for
# the bring-up window, and the only way to get Caddy up before the
# real cert exists without splitting into two code paths.
set -euo pipefail
# Disable core dumps for this script. openssl runs with the unencrypted
# privkey in process memory; a SIGSEGV core file would leak it to whoever
# can read /var/lib/systemd/coredump (typically root + adm group). Cheap
# defence in depth — this script is short-lived and has no debug needs.
ulimit -c 0

cd /opt/agnes
# Read only the infra-controlled keys this script needs from
# /opt/agnes/.env, rather than bash-sourcing the whole file. (Deliberately
# no count here: it went stale twice. The set is the assignments below plus
# the profile signals read inline in the compose block, one of which is a
# secret and is therefore only ever tested, never assigned.) The .env also
# holds free-text app config (AGNES_INSTANCE_CUSTOM_PREAMBLE,
# AGNES_INSTANCE_BRAND, …) whose values can contain shell metacharacters
# (backticks, `>`, `$`, quotes); `. .env` executes those and aborts under
# `set -e`, which would silently stop daily cert rotation. Docker Compose
# parses .env with its own safe parser, so only host-side sourcing was
# affected. They are all infra-controlled URLs / a path / a domain / an
# X.509 subject / overlay and profile lists / a replica count — no free
# text; the VALUE is never shell-evaluated (TLS_CSR_SUBJECT keeps its
# spaces/commas — only surrounding quotes are stripped).
_env_get() {
  grep -m1 -E "^$1=" /opt/agnes/.env 2>/dev/null \
    | sed -e "s/^$1=//" -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'\$/\1/" || true
}
# Assign separately from `export` (SC2155: avoid masking the substitution's rc).
TLS_FULLCHAIN_URL="$(_env_get TLS_FULLCHAIN_URL)"
TLS_PRIVKEY_URL="$(_env_get TLS_PRIVKEY_URL)"
TLS_CSR_SUBJECT="$(_env_get TLS_CSR_SUBJECT)"
DOMAIN="$(_env_get DOMAIN)"
AGNES_ARTIFACTS_HOST="$(_env_get AGNES_ARTIFACTS_HOST)"
DOMAIN_ALIAS="$(_env_get DOMAIN_ALIAS)"
STATE_DIR="$(_env_get STATE_DIR)"
# COMPOSE_FILE is the reconcile CANDIDATE, not the answer — the deploy layer
# writes overlays here that no resolver knows about (dispatcher, m-tier,
# kai-agent). See the compose block at the bottom.
COMPOSE_FILE="$(_env_get COMPOSE_FILE)"
# extraction-worker replica count, written by startup-script.sh.tpl from the
# module's `extraction_worker_replicas`. Same read and same `:-1` default as
# agnes-auto-upgrade.sh; see the --scale block in the recreate branch.
EXTRACTION_WORKER_REPLICAS="$(_env_get AGNES_EXTRACTION_WORKER_REPLICAS)"
# Profiles the deploy layer configured (e.g. the m-tier topology's
# `COMPOSE_PROFILES=mtier`). Folded into explicit flags in the compose block.
COMPOSE_PROFILES="$(_env_get COMPOSE_PROFILES)"
export TLS_FULLCHAIN_URL TLS_PRIVKEY_URL TLS_CSR_SUBJECT DOMAIN STATE_DIR COMPOSE_FILE \
       EXTRACTION_WORKER_REPLICAS COMPOSE_PROFILES

[ -n "${TLS_FULLCHAIN_URL:-}" ] || { echo "TLS_FULLCHAIN_URL empty — nothing to rotate"; exit 0; }

# STATE_DIR is the host path that backs the writable state disk. Defaults
# to /data/state for backward compatibility with the legacy nested-mount
# layout; set STATE_DIR=/data-state in /opt/agnes/.env for the flat layout.
# See docs/state-dir.md.
STATE_DIR="${STATE_DIR:-/data/state}"
CERT_DIR="$STATE_DIR/certs"
mkdir -p "$CERT_DIR"
# Match the agnes UID baked into the app image (Dockerfile: useradd --uid 999).
# Without this, whoever happens to win the create race (this script as root
# vs. the app container's first volume-init touch as 999) decides ownership;
# when root wins, mode 700 leaves the container unable to read its own certs
# and `_read_agnes_ca_pem()` silently returns None, suppressing the trust-
# bootstrap block in the /install setup prompt. `|| true` keeps the script
# resilient on hosts where the GID is reserved (chgrp on a non-existent
# numeric GID is fine on Linux but pedantically fails on some BSD-derived
# tooling); if the chown itself fails we keep going and surface the
# resulting permission error from the next refetch step instead.
chown 999:999 "$CERT_DIR" || true
chmod 700 "$CERT_DIR"

CHANGED=0
TMP=$(mktemp); trap 'rm -f "$TMP"' EXIT

refetch() {
  local url="$1" dest="$2" mode="$3" kind="$4"
  # IMPORTANT: tls-fetch.sh may fail (404, empty body, auth error,
  # invalid PEM, redirect attempt). When the caller sits behind
  # `if ! refetch`, bash disables `set -e` for everything inside the
  # condition — so without an explicit exit-code check we would fall
  # through to `install` and overwrite $dest with whatever stale bytes
  # the PREVIOUS refetch call left in $TMP. That turned the "fullchain
  # unavailable → fall back to self-signed" branch into a "fullchain
  # file filled with privkey bytes" bug. Check explicitly and return 1
  # on any fetch failure so the caller's fallback branch fires cleanly.
  if ! /usr/local/bin/tls-fetch.sh "$url" "$TMP" "$mode" "$kind"; then
    return 1
  fi
  if [ ! -f "$dest" ] || ! cmp -s "$TMP" "$dest"; then
    if [ "$kind" = cert ] && ! vet_fullchain "$TMP" "$dest" "${DOMAIN:-localhost}"; then
      return 2
    fi
    install -m "$mode" "$TMP" "$dest"
    echo "$(date -Is) rotated $(basename "$dest")"
    CHANGED=1
  fi
}

# Private key handling.
#
desired_sans() {
  local cn="$1" seen=" $1 " extra
  printf '%s\n' "$cn"
  for extra in "${AGNES_ARTIFACTS_HOST:-}" "${DOMAIN_ALIAS:-}"; do
    case "$extra" in
      ""|127.0.0.1:*|localhost:*|*:*) continue ;;
    esac
    case "$seen" in *" $extra "*) continue ;; esac
    seen="${seen}${extra} "
    printf '%s\n' "$extra"
  done
}

san_ext_value() {
  local out="" name
  while IFS= read -r name; do
    out="${out:+$out,}DNS:$name"
  done < <(desired_sans "$1")
  printf '%s' "$out"
}

write_csr_conf() {
  local cn="$1" conf="$2" index=1 name
  cat > "$conf" <<CFG
[ req ]
prompt             = no
distinguished_name = req_distinguished_name
req_extensions     = ext

[ req_distinguished_name ]
CN = $cn

[ ext ]
keyUsage         = digitalSignature, keyEncipherment
extendedKeyUsage = serverAuth
subjectAltName   = @subject_alt_names

[ subject_alt_names ]
CFG
  while IFS= read -r name; do
    echo "DNS.${index} = ${name}" >> "$conf"
    index=$((index + 1))
  done < <(desired_sans "$cn")
}

covers_sans() {
  local kind="$1" file="$2" cn="$3" present name
  [ -s "$file" ] || return 1
  if [ "$kind" = csr ]; then
    present=$(openssl req -in "$file" -noout -text 2>/dev/null) || return 1
  else
    present=$(openssl x509 -in "$file" -noout -text 2>/dev/null) || return 1
  fi
  present=$(printf '%s\n' "$present" | tr ',' '\n' | sed -n 's/^ *DNS://p')
  while IFS= read -r name; do
    san_list_covers "$present" "$name" || return 1
  done < <(desired_sans "$cn")
}

san_list_covers() {
  local sans want parent san
  sans=$(printf '%s\n' "$1" | tr '[:upper:]' '[:lower:]')
  want=$(printf '%s' "$2" | tr '[:upper:]' '[:lower:]')
  parent="${want#*.}"
  case "$parent" in
    *.*) ;;
    *) parent="" ;;
  esac
  case "$want" in
    *:*) parent="" ;;
    *[!0-9.]*) ;;
    *) parent="" ;;
  esac
  while IFS= read -r san; do
    [ "$san" = "$want" ] && return 0
    [ -n "$parent" ] && [ "$san" = "*.$parent" ] && return 0
  done <<< "$sans"
  return 1
}

missing_sans() {
  local file="$1" cn="$2" present name
  present=$(openssl x509 -in "$file" -noout -text 2>/dev/null | tr ',' '\n' | sed -n 's/^ *DNS://p') || true
  while IFS= read -r name; do
    san_list_covers "$present" "$name" || printf '%s\n' "$name"
  done < <(desired_sans "$cn")
}

certificate_matches_key() {
  local cert_pub key_pub
  cert_pub=$(openssl x509 -in "$1" -noout -pubkey 2>/dev/null) || return 1
  key_pub=$(openssl pkey -in "$2" -passin pass: -pubout 2>/dev/null) || return 1
  [ -n "$cert_pub" ] && [ "$cert_pub" = "$key_pub" ]
}

current_cert_is_trusted_and_valid() {
  local file="$1" min_validity_seconds=172800
  [ -s "$file" ] || return 1
  openssl x509 -in "$file" -noout -checkend "$min_validity_seconds" >/dev/null 2>&1 || return 1
  if [ -s "$CERT_DIR/privkey.pem" ]; then
    certificate_matches_key "$file" "$CERT_DIR/privkey.pem" || return 1
  fi
  [ "$(openssl x509 -in "$file" -noout -issuer_hash 2>/dev/null)" != "$(openssl x509 -in "$file" -noout -subject_hash 2>/dev/null)" ]
}

vet_fullchain() {
  local new="$1" current="$2" cn="$3" missing current_missing="" lost="" name
  missing=$(missing_sans "$new" "$cn")
  [ -z "$missing" ] && return 0
  if current_cert_is_trusted_and_valid "$current"; then
    current_missing=$(missing_sans "$current" "$cn")
    while IFS= read -r name; do
      printf '%s\n' "$current_missing" | grep -Fxq -- "$name" || lost="${lost:+$lost, }$name"
    done <<< "$missing"
  fi
  if [ -n "$lost" ]; then
    echo "$(date -Is) ERROR: the fullchain at TLS_FULLCHAIN_URL does not cover $lost, which the installed certificate covers — NOT installed, keeping the current $current. Publish a certificate covering $(san_ext_value "$cn") at TLS_FULLCHAIN_URL; if you use the CSR this host generated, that is $CERT_DIR/cert.csr." >&2
    return 1
  fi
  echo "$(date -Is) ERROR: the fullchain at TLS_FULLCHAIN_URL does not cover $(printf '%s' "$missing" | paste -sd, - | sed 's/,/, /g') — installing it anyway because no CA-signed certificate covering them, matching the private key and valid for at least two more days is installed. Publish a certificate covering $(san_ext_value "$cn") at TLS_FULLCHAIN_URL; if you use the CSR this host generated, that is $CERT_DIR/cert.csr." >&2
  return 0
}

# Three modes (decided per-VM in the infra repo's local.vm_tls):
#
#   1. TLS_PRIVKEY_URL set (sm://, gs://, https://, file://) — fetch it
#      every rotate tick. Used by VMs that keep the key in Secret
#      Manager or similar for VM-replace resilience (legacy pattern).
#
#   2. TLS_PRIVKEY_URL empty AND $CERT_DIR/privkey.pem already on disk
#      — reuse the on-disk key, never fetch. The file survives the VM
#      for the lifetime of /data's persistence.
#
#   3. TLS_PRIVKEY_URL empty AND no on-disk key — generate an RSA-2048
#      key + a CSR against $DOMAIN in place. This is the "fresh VM"
#      bring-up path: the key never leaves the VM, and the CSR is
#      written to $CERT_DIR/cert.csr for the operator to grab via
#      `gcloud compute ssh … sudo cat /data/state/certs/cert.csr` and
#      attach to the SECURITY Jira that requests public-cert signing.
#      Until Security publishes the real fullchain, the self-signed
#      fallback below keeps Caddy serving HTTPS against this same key.
if [ -n "${TLS_PRIVKEY_URL:-}" ]; then
  if ! refetch "$TLS_PRIVKEY_URL" "$CERT_DIR/privkey.pem" 600 key; then
    if [ ! -s "$CERT_DIR/privkey.pem" ]; then
      echo "ERROR: privkey fetch failed and no cached copy exists — aborting" >&2
      exit 1
    fi
    echo "$(date -Is) privkey fetch failed; keeping cached $CERT_DIR/privkey.pem"
  fi
elif [ ! -s "$CERT_DIR/privkey.pem" ]; then
  CN="${DOMAIN:-localhost}"
  # Site-specific CSR subject (C/ST/L/O fields) comes from
  # TLS_CSR_SUBJECT in /opt/agnes/.env — the deployer's infra layer
  # writes it with its PKI conventions. This script stays generic;
  # default to a minimal /CN=<hostname> when the var is unset so the
  # CSR is still syntactically valid but carries no org metadata the
  # deployer didn't choose.
  SUBJECT="${TLS_CSR_SUBJECT:-/CN=$CN}"
  echo "$(date -Is) no privkey — generating RSA-2048 key + CSR (subject: $SUBJECT)"
  CSR_CONF=$(mktemp)
  write_csr_conf "$CN" "$CSR_CONF"
  umask 077
  openssl req -newkey rsa:2048 \
    -keyout "$CERT_DIR/privkey.pem" \
    -out "$CERT_DIR/cert.csr" \
    -subj "$SUBJECT" \
    -config "$CSR_CONF" -extensions ext -nodes 2>/dev/null
  chmod 600 "$CERT_DIR/privkey.pem"
  chmod 644 "$CERT_DIR/cert.csr"
  rm -f "$CSR_CONF"
  echo "$(date -Is) privkey.pem + cert.csr written to $CERT_DIR"
  echo "$(date -Is) ACTION: send $CERT_DIR/cert.csr to your certificate authority for signing — the CSR is public and safe to transit; the key never leaves this VM."
fi

if [ -s "$CERT_DIR/privkey.pem" ] && [ -s "$CERT_DIR/fullchain.pem" ]; then
  CN="${DOMAIN:-localhost}"
  if ! covers_sans cert "$CERT_DIR/fullchain.pem" "$CN" && ! covers_sans csr "$CERT_DIR/cert.csr" "$CN"; then
    SUBJECT="${TLS_CSR_SUBJECT:-/CN=$CN}"
    CSR_CONF=$(mktemp)
    write_csr_conf "$CN" "$CSR_CONF"
    if openssl req -new -key "$CERT_DIR/privkey.pem" -passin pass: \
      -out "$CERT_DIR/cert.csr" \
      -subj "$SUBJECT" \
      -config "$CSR_CONF" -extensions ext 2>/dev/null; then
      chmod 644 "$CERT_DIR/cert.csr"
      rm -f "$CSR_CONF"
      echo "$(date -Is) current fullchain.pem does not cover every configured host — regenerated $CERT_DIR/cert.csr from the existing key (SANs: $(san_ext_value "$CN"))"
      echo "$(date -Is) ACTION: submit $CERT_DIR/cert.csr to your certificate authority, then publish the signed fullchain at TLS_FULLCHAIN_URL — the next rotate tick installs it; the key was not replaced."
    else
      rm -f "$CSR_CONF"
      echo "$(date -Is) ERROR: $CERT_DIR/privkey.pem cannot be read without a passphrase — cert.csr was not regenerated. Request a certificate covering $(san_ext_value "$CN") for that key yourself, or replace it with an unencrypted key." >&2
    fi
  fi
fi

# Real cert fetch. On failure, fall back to self-signed IFF no
# fullchain exists yet. If one exists (prior real OR prior self-signed)
# keep it — a transient fetch failure should not churn certs.
FULLCHAIN_RC=0
refetch "$TLS_FULLCHAIN_URL" "$CERT_DIR/fullchain.pem" 644 cert || FULLCHAIN_RC=$?
if [ "$FULLCHAIN_RC" -eq 1 ]; then
  if [ ! -s "$CERT_DIR/fullchain.pem" ]; then
    echo "$(date -Is) real cert unavailable at $TLS_FULLCHAIN_URL — generating 30-day self-signed"
    if [ ! -s "$CERT_DIR/privkey.pem" ]; then
      echo "ERROR: no privkey available — cannot self-sign" >&2
      exit 1
    fi
    CN="${DOMAIN:-localhost}"
    # Same parametrisation as the CSR branch above — site-specific PKI
    # fields belong in the deployer's .env, not in this script. Keeps
    # the self-signed bring-up cert consistent with whatever the eventual
    # CA-signed cert will say.
    SUBJECT="${TLS_CSR_SUBJECT:-/CN=$CN}"
    openssl req -x509 -new -key "$CERT_DIR/privkey.pem" -passin pass: \
      -out "$CERT_DIR/fullchain.pem" -days 30 \
      -subj "$SUBJECT" \
      -addext "subjectAltName=$(san_ext_value "$CN")" \
      -addext "basicConstraints=critical,CA:FALSE" \
      -addext "keyUsage=digitalSignature,keyEncipherment" \
      -addext "extendedKeyUsage=serverAuth" 2>/dev/null
    chmod 644 "$CERT_DIR/fullchain.pem"
    echo "$(date -Is) self-signed fullchain.pem installed (CN=$CN)"
    CHANGED=1
  else
    echo "$(date -Is) fetch failed but cached fullchain.pem exists — keeping it"
  fi
fi

if [ "$CHANGED" -eq 1 ]; then
  # The overlay chain comes from the single shared resolver, never from a
  # list kept here: it is what knows whether this instance runs the
  # postgres side-car, and reconciling it against /opt/agnes/.env keeps the
  # deploy-layer overlays this script has no opinion about. Sourced by
  # absolute path, as agnes-auto-upgrade.sh does it.
  #
  # Its absence is not fatal on its own. The reload below only signals a
  # container that is already running, so it stays available; only the
  # `up -d` that RECREATES services needs an authoritative chain, and that
  # one refuses rather than guessing.
  RESOLVER="/opt/agnes/scripts/ops/agnes-compose-file.sh"
  RESOLVED=0
  if [ -f "$RESOLVER" ]; then
    # shellcheck source=./agnes-compose-file.sh
    . "$RESOLVER"
    COMPOSE_FILE="$(agnes_compose_file_reconcile \
      "$(agnes_resolve_compose_file /opt/agnes "$STATE_DIR")" "${COMPOSE_FILE:-}")"
    RESOLVED=1
  else
    echo "WARN: $RESOLVER missing — reloading a running caddy from /opt/agnes/.env's own COMPOSE_FILE, but the stack will not be recreated from a guessed chain" >&2
  fi
  export COMPOSE_FILE
  echo "$(date -Is) compose overlays: $COMPOSE_FILE"

  # This block manages the BASE `caddy` service. The role-split overlay
  # terminates TLS upstream instead (deploy/caddy/Caddyfile.mtier serves a
  # plain :8080), so there is nothing here to reload — and asking compose
  # for a tls-profile project there is not even valid, because the overlay
  # puts `app` behind the `standalone` profile while base `caddy` still
  # declares `depends_on: app`.
  case ":$COMPOSE_FILE:" in
    *":docker-compose.mtier.yml:"*)
      echo "$(date -Is) role-split topology — TLS is terminated upstream of the base caddy service; certs rotated, stack untouched"
      exit 0
      ;;
  esac

  # Docker compose ignores COMPOSE_PROFILES entirely the moment ANY
  # --profile flag is present, and every call below passes one. So each
  # profile this instance actually runs has to become a flag here too, or a
  # recovery that finds Caddy AND a sidecar down brings up the base and TLS
  # services and leaves the apps-runner / egress proxy behind. Same assembly
  # as agnes-auto-upgrade.sh, including the guards against a profile the
  # .env already carries being appended twice.
  PROFILE_ARGS=()
  if [ -n "${COMPOSE_PROFILES:-}" ]; then
    IFS=',' read -ra _cp_list <<< "$COMPOSE_PROFILES"
    for _cp in "${_cp_list[@]}"; do
      [ -n "$_cp" ] && PROFILE_ARGS+=( --profile "$_cp" )
    done
  fi
  [[ " ${PROFILE_ARGS[*]-} " == *" tls "* ]] || PROFILE_ARGS+=( --profile tls )
  APPS_PROFILE_WANTED=0
  case "$(_env_get AGNES_DATA_APPS_ENABLED)" in
    1|true|TRUE|yes|on) APPS_PROFILE_WANTED=1 ;;
  esac
  # Same sidecar, the chat sandbox runner and the kai-agent engine's
  # E2B-compatible gateway. The gateway key is a secret: tested, never
  # assigned and never printed.
  [ "$(_env_get AGNES_CHAT_PROVIDER)" = "docker" ] && APPS_PROFILE_WANTED=1
  [ -n "$(_env_get KAI_SANDBOX_GATEWAY_KEY)" ] && APPS_PROFILE_WANTED=1
  if [ "$APPS_PROFILE_WANTED" = "1" ] && [[ " ${PROFILE_ARGS[*]-} " != *" apps "* ]]; then
    PROFILE_ARGS+=( --profile apps )
  fi
  # Derived from the configured egress mode through the shared gate, so this
  # run can never disagree with the boot script or with the app, which reads
  # its ChatConfig from the same instance.yaml. Only available when the
  # resolver was sourced.
  if [ "$RESOLVED" -eq 1 ] && agnes_chat_egress_allowlist_active "$STATE_DIR" \
      && [[ " ${PROFILE_ARGS[*]-} " != *" chat-docker-egress "* ]]; then
    PROFILE_ARGS+=( --profile chat-docker-egress )
  fi

  # docker compose reads COMPOSE_FILE from the environment, so no -f flags.
  # ps --status flag requires Compose v2.6.1+; if your VMs are older,
  # replace with `ps --format '{{.Service}} {{.State}}'` and filter on the
  # State column.
  if docker compose ${PROFILE_ARGS[@]+"${PROFILE_ARGS[@]}"} ps --status=running --format '{{.Service}}' 2>/dev/null | grep -q '^caddy$'; then
    # Caddy running — graceful reload via SIGUSR1 picks up the new
    # cert without dropping connections.
    docker compose ${PROFILE_ARGS[@]+"${PROFILE_ARGS[@]}"} kill -s SIGUSR1 caddy >/dev/null 2>&1 \
      && echo "$(date -Is) caddy reloaded" \
      || echo "$(date -Is) caddy reload signal failed"
  elif [ "$RESOLVED" -eq 1 ]; then
    # Caddy not running yet — first time certs land on this VM, or
    # operator hasn't brought up the tls profile yet. Flip the stack
    # in place so this script is self-sufficient: no separate manual
    # `docker compose up` step after seeding certs.
    #
    # This is a project-wide recreate, so it owes the same two lifecycle
    # rules agnes-auto-upgrade.sh applies to every bare `up -d`.
    echo "$(date -Is) caddy not running — bringing tls profile up"

    # `up -d` with no `--scale` re-asserts a service's default replica
    # count, collapsing a multi-replica extraction lane to one container.
    # Gated on the reconciled chain carrying the overlay: --scale for a
    # service the resolved config does not define errors "no such service".
    SCALE_ARGS=()
    if [[ ":$COMPOSE_FILE:" == *":docker-compose.extraction.yml:"* ]]; then
      SCALE_ARGS=( --scale "extraction-worker=${EXTRACTION_WORKER_REPLICAS:-1}" )
    fi

    # The optional kai-agent engine overlay carries a one-shot migrator that
    # fails independently of the base stack. `set -o pipefail` is on, so a
    # strict full-chain `up -d` would abort here before caddy exists — and
    # the certs are already written, so the next tick sees CHANGED=0 and
    # never returns. Same split the startup script and agnes-auto-upgrade.sh
    # apply: base stack strictly with the overlay filtered out, then the
    # full list tolerantly.
    if [[ ":$COMPOSE_FILE:" == *":docker-compose.kai-agent.yml:"* ]]; then
      _kai_full_compose_file="$COMPOSE_FILE"
      COMPOSE_FILE=$(printf '%s' "$COMPOSE_FILE" | tr ':' '\n' \
        | grep -vx 'docker-compose.kai-agent.yml' | paste -sd: -)
      export COMPOSE_FILE
      docker compose ${PROFILE_ARGS[@]+"${PROFILE_ARGS[@]}"} up -d ${SCALE_ARGS[@]+"${SCALE_ARGS[@]}"} 2>&1 | tail -5
      COMPOSE_FILE="$_kai_full_compose_file"
      export COMPOSE_FILE
      docker compose ${PROFILE_ARGS[@]+"${PROFILE_ARGS[@]}"} up -d ${SCALE_ARGS[@]+"${SCALE_ARGS[@]}"} 2>&1 | tail -5 \
        || echo "$(date -Is) kai-agent engine sidecar failed to start; base stack incl. caddy is up — next rotation retries"
    else
      docker compose ${PROFILE_ARGS[@]+"${PROFILE_ARGS[@]}"} up -d ${SCALE_ARGS[@]+"${SCALE_ARGS[@]}"} 2>&1 | tail -5
    fi
  else
    echo "ERROR: caddy is not running and $RESOLVER is missing — certs are rotated, but the stack is left exactly as it is rather than recreated from a guessed compose overlay chain" >&2
    exit 1
  fi
fi
