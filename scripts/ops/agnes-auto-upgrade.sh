#!/bin/bash
# Deployed to /usr/local/bin/agnes-auto-upgrade.sh on the VM.
# Cron fires it every 5 min; pulls latest image for the pinned AGNES_TAG
# and recreates containers only if the digest moved.
#
# Cert-aware: if ${STATE_DIR}/certs/{fullchain,privkey}.pem both exist
# (populated by agnes-tls-rotate.sh), enables the tls overlay so Caddy
# fronts :443. Absence → plain HTTP on :8000.
#
# STATE_DIR is the host path that backs the writable state disk. It
# defaults to /data/state for backward compatibility with the legacy
# nested-mount layout (sdb at /data, sdc nested under /data/state).
# Set STATE_DIR=/data-state in /opt/agnes/.env for the flat layout
# (sdb at /data, sdc parallel at /data-state) — see docs/state-dir.md.
set -euo pipefail
cd /opt/agnes

if [ -f runtime-control/chat-runtime-host.json ] || [ -f runtime-control/chat-runtime-host.pending.json ]; then
  logger -t agnes-auto-upgrade "managed chat runtime requires an explicit maintenance reconciliation"
  exit 0
fi

# Single-instance guard. GCE live migration / clock-jump events make
# cron deliver several catch-up ticks in a single second (saw 4 ticks
# in ≤2s on a freshly-migrated VM), and parallel runs of this script
# race on `docker compose pull` + `docker images --digest` — different
# runners observe different digest values for the same tag, the diff
# trips the "image digest moved" branch, and a `docker compose up -d`
# fires for an upgrade that hasn't actually happened. flock with -n
# (non-blocking) means the second runner exits cleanly without
# log-spamming; the next regular 5-min tick handles whatever real
# change is pending. /var/lock survives reboots on Ubuntu (tmpfs is
# recreated at boot, but that's fine — the lock only needs to be
# unique among concurrently-running processes).
exec 9>/var/lock/agnes-auto-upgrade.lock
flock -n 9 || {
  logger -t agnes-auto-upgrade "another instance holds the lock — exiting"
  exit 0
}

# Read only the three infra-controlled keys this script needs from
# /opt/agnes/.env, rather than bash-sourcing the whole file. The .env also
# carries free-text app config (AGNES_INSTANCE_CUSTOM_PREAMBLE,
# AGNES_INSTANCE_BRAND, …) whose values can contain shell metacharacters
# (backticks, `>`, `$`, quotes). `. /opt/agnes/.env` executed those and
# aborted with a syntax error, silently blocking every 5-min upgrade tick.
# Docker Compose parses .env with its own safe parser, so only this
# host-side sourcing was affected. AGNES_TAG / STATE_DIR / COMPOSE_FILE are
# all simple tokens (tag, path, colon-separated file list) — no free text —
# so extracting them line-by-line is both sufficient and injection-proof.
_env_get() {
  # First KEY= line wins (startup.sh writes each once; env-reconcile upserts
  # in place). Strips one surrounding layer of single/double quotes; the
  # VALUE is never shell-evaluated. Always exits 0 (missing key → empty →
  # the ${VAR:-default} fallbacks below apply).
  grep -m1 -E "^$1=" /opt/agnes/.env 2>/dev/null \
    | sed -e "s/^$1=//" -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'\$/\1/" || true
}
# Assign separately from `export` so shellcheck (SC2155) doesn't flag the
# command substitution's return value as masked.
AGNES_TAG="$(_env_get AGNES_TAG)"
STATE_DIR="$(_env_get STATE_DIR)"
COMPOSE_FILE="$(_env_get COMPOSE_FILE)"
# SCHEDULER_API_TOKEN: same shared secret startup-script.sh.tpl mints for
# the scheduler container (see services/scheduler/__main__.py) — reused
# here as the `Authorization: Bearer` credential for the data-refresh-job
# defer probe below (GET /api/jobs is Depends(require_admin), and this
# token resolves to the synthetic scheduler@system.local admin user).
# COMPOSE_PROFILES: docker compose honors this exactly like COMPOSE_FILE
# (both are picked up automatically once exported) — an operator opts a
# VM into the role-split (m-tier) topology purely by setting COMPOSE_FILE
# to include docker-compose.mtier.yml and COMPOSE_PROFILES=mtier in
# /opt/agnes/.env; no change to how this script invokes `docker compose`
# is needed. Wiring the Terraform module to set these by default is a
# later wave (this one only makes the host scripts role-split-ready).
SCHEDULER_API_TOKEN="$(_env_get SCHEDULER_API_TOKEN)"
if [ -x /opt/agnes/scripts/ops/agnes-computers-host.sh ]; then
  STATE_DIR="${STATE_DIR:-/data/state}" timeout 900 /opt/agnes/scripts/ops/agnes-computers-host.sh \
    || logger -t agnes-auto-upgrade "computers host setup failed; its reason is in this tick's log"
fi
COMPOSE_PROFILES="$(_env_get COMPOSE_PROFILES)"
# AGNES_IMAGE_REPO: alternate registry/repository for the app image (e.g. a
# GCP Artifact Registry mirror when the default registry needs auth the VM
# doesn't have). Written by startup-script.sh.tpl from the module's
# `image_repo` variable; empty → the compose files' default. Exported so
# `docker compose` interpolates the same repo this script pulls/inspects.
# Hosted data apps run under the `apps` compose profile, applied as a --profile
# flag below (NOT via COMPOSE_PROFILES: compose ignores that env var whenever any
# --profile flag — e.g. `--profile tls` — is present; the two are not merged).
DATA_APPS_ENABLED="$(_env_get AGNES_DATA_APPS_ENABLED)"
CHAT_PROVIDER="$(_env_get AGNES_CHAT_PROVIDER)"
# The runtime image data apps actually run. Pre-pulled below so the first
# deploy on this host isn't a 1.3 GB fetch inside the runner's request.
DATA_APPS_RUNTIME_IMAGE="$(_env_get AGNES_DATA_APPS_RUNTIME_IMAGE)"
AGNES_IMAGE_REPO="$(_env_get AGNES_IMAGE_REPO)"
# extraction-worker replica count (TCRD-296 gap #76) — written by
# startup-script.sh.tpl from the module's `extraction_worker_replicas`.
# Default 1 when unset (an older release's .env, or the lane disabled).
EXTRACTION_WORKER_REPLICAS="$(_env_get AGNES_EXTRACTION_WORKER_REPLICAS)"

# Upper bound on how long the sync-defer guard below may hold a pending
# upgrade back. Unset (the default) keeps the original behavior: defer for
# as long as a sync or data-refresh keeps running. A busy instance whose
# refresh schedule overlaps most ticks can starve a deploy indefinitely
# that way — measured 19 minutes of consecutive deferrals on a dev box —
# so an operator can cap it here. `0` never defers at all (the right value
# for a dev instance, where losing an in-flight refresh costs nothing and
# the scheduler re-runs it anyway); a positive value recreates once the
# pending drift has waited that many seconds. Non-numeric input is treated
# as unset, so a typo degrades to the safe, unbounded behavior.
UPGRADE_MAX_DEFER_SECONDS="$(_env_get AGNES_UPGRADE_MAX_DEFER_SECONDS)"
case "$UPGRADE_MAX_DEFER_SECONDS" in
    ""|*[!0-9]*) UPGRADE_MAX_DEFER_SECONDS="" ;;
esac
export AGNES_TAG STATE_DIR COMPOSE_FILE SCHEDULER_API_TOKEN COMPOSE_PROFILES AGNES_IMAGE_REPO

STATE_DIR="${STATE_DIR:-/data/state}"

# Per-instance upgrade freeze (TCRD-238). An admin sets it through
# POST /api/admin/upgrade-freeze, which writes a UTC epoch into this marker
# on the shared state disk — the same channel instance.yaml already rides,
# so the freeze holds even while app containers are being recreated, which
# is exactly when it matters. Rules, shared with the API's reader:
#   - a plain-epoch value in the future  -> skip this tick, log remaining time
#   - absent, expired, or non-numeric    -> fail OPEN (a corrupt marker must
#     never freeze the fleet forever); non-numeric is logged so it's findable
# The API caps freezes at 72h; a hand-written longer epoch still works but
# every skipped tick logs, so a forgotten freeze is visible in syslog.
FREEZE_MARKER="${STATE_DIR}/upgrade-freeze-until"
if [ -f "$FREEZE_MARKER" ]; then
  FREEZE_UNTIL="$(head -c 32 "$FREEZE_MARKER" | tr -d '[:space:]')"
  if printf '%s' "$FREEZE_UNTIL" | grep -qE '^[0-9]+$'; then
    NOW_EPOCH="$(date +%s)"
    if [ "$FREEZE_UNTIL" -gt "$NOW_EPOCH" ]; then
      logger -t agnes-auto-upgrade \
        "upgrade freeze in force for another $(( (FREEZE_UNTIL - NOW_EPOCH) / 60 )) min (until epoch ${FREEZE_UNTIL}) — skipping tick"
      exit 0
    fi
    # Expired: tidy up so status reads clean and the next admin GET is honest.
    rm -f "$FREEZE_MARKER"
  else
    logger -t agnes-auto-upgrade \
      "upgrade-freeze marker holds a non-numeric value — ignoring it (fail-open)"
  fi
fi

# Shared alert-webhook config (same file + payload contract as
# agnes-watchdog.sh / agnes-db-backup.sh): empty WEBHOOK_URL = log-only.
# Used below when a role-split rolling recreate has to abort mid-rollout.
[ -f /etc/agnes-watchdog.env ] && . /etc/agnes-watchdog.env
WEBHOOK_URL="${WEBHOOK_URL:-}"

send_rollout_alert() {
    local msg="$1"
    logger -t agnes-auto-upgrade "$msg"
    [ -n "$WEBHOOK_URL" ] || return 0
    local esc
    esc=$(printf '%s' "$msg" | sed 's/\\/\\\\/g; s/"/\\"/g' | awk '{printf "%s\\n", $0}')
    curl -sf -m 10 -X POST -H 'Content-Type: application/json' \
        -d "{\"text\": \"$esc\"}" "$WEBHOOK_URL" >/dev/null 2>&1 \
        || logger -t agnes-auto-upgrade "webhook send failed"
}

# Fail-fast guard: if the VM has a config disk attached, it MUST be
# mounted at $STATE_DIR before any container action. Otherwise the
# app would write state onto the parent filesystem and lose it on the
# next container recreate — the regression that motivated this guard.
# Three retries (mount may race with udev on cold boot) then hard exit.
CONFIG_DEVICE=/dev/disk/by-id/google-config-disk
if [ -e "$CONFIG_DEVICE" ]; then
  attempt=0
  while [ $attempt -lt 3 ]; do
    attempt=$((attempt + 1))
    if mountpoint -q "$STATE_DIR"; then
      expected_dev=$(readlink -f "$CONFIG_DEVICE")
      actual_dev=$(findmnt -n -o SOURCE "$STATE_DIR")
      if [ "$expected_dev" = "$actual_dev" ]; then
        break
      fi
      logger -t agnes-auto-upgrade "WARN: $STATE_DIR on $actual_dev, expected $expected_dev — attempting remount"
      umount "$STATE_DIR" 2>/dev/null || true
    fi
    mount "$CONFIG_DEVICE" "$STATE_DIR" 2>/dev/null || true
    sleep $((attempt * 2))
  done

  if ! mountpoint -q "$STATE_DIR" || \
     [ "$(readlink -f "$CONFIG_DEVICE")" != "$(findmnt -n -o SOURCE "$STATE_DIR")" ]; then
    logger -t agnes-auto-upgrade "FATAL: config disk not mounted at $STATE_DIR — refusing to start containers"
    echo "FATAL: $STATE_DIR is not backed by the config disk." >&2
    echo "       Refusing to run docker compose — app state must land on the config disk, not the parent filesystem." >&2
    echo "       Inspect: mount | grep $STATE_DIR ; ls /dev/disk/by-id/google-config-disk" >&2
    exit 1
  fi

  # Re-apply propagation in case a prior container teardown reset it.
  # Idempotent — safe to call when already private.
  mount --make-rprivate /data 2>/dev/null || true
  mount --make-rprivate "$STATE_DIR" 2>/dev/null || true
fi

IMAGE="${AGNES_IMAGE_REPO:-ghcr.io/keboola/agnes-the-ai-analyst}:${AGNES_TAG:-stable}"
# Array form (vs. word-split string) — quoted expansion survives paths
# with spaces and is the modern bash idiom. Functionally identical here
# since /opt/agnes paths are tame, but it's a cheap habit to keep.
#
# COMPOSE_FILE here still holds whatever raw value _env_get read from
# /opt/agnes/.env above (possibly empty, possibly stale — .env is NOT the
# authoritative source). The actual list is finalized further down, AFTER
# the config re-fetch below (Devin Review caught a prior version of this
# comment: the TLS/gcp-logging file checks must run against the
# POST-fetch state, or a Caddyfile that just landed this tick doesn't
# engage `--profile tls` until the NEXT tick) via the single shared
# resolver (scripts/ops/agnes-compose-file.sh), which reads
# /data/state/instance.yaml directly rather than trusting .env — see that
# file's header for why: state-applier flips instance.yaml's
# database.backend but never touches .env, so trusting .env alone lost a
# backend flip until the next reboot.
# Fold any COMPOSE_PROFILES from .env (e.g. the m-tier topology's
# ``COMPOSE_PROFILES=mtier``) into explicit ``--profile`` flags up front. Docker
# compose ignores COMPOSE_PROFILES entirely the moment ANY ``--profile`` flag is
# present (they are not merged), so once we add ``--profile tls``/``--profile
# apps`` below a bare COMPOSE_PROFILES env value would be silently dropped —
# flipping ROLE_SPLIT off on an mtier VM. Converting it to flags here keeps every
# profile active regardless of the tls/apps combination.
PROFILE_ARGS=()
if [ -n "$COMPOSE_PROFILES" ]; then
    IFS=',' read -ra _cp_list <<< "$COMPOSE_PROFILES"
    for _cp in "${_cp_list[@]}"; do
        [ -n "$_cp" ] && PROFILE_ARGS+=( --profile "$_cp" )
    done
fi

# Docker GC. Deliberately OUTSIDE the drift block below, and ahead of
# BOTH pulls (the artifact-refresh `docker pull` right below and the
# `docker compose pull` further down): `docker image prune -f` used to be
# the last statement inside that block, so a VM reclaimed disk only on a
# tick that happened to recreate containers — never on a box already
# sitting on the current image, and never when the recreate aborted
# (role-split) or was deferred. Garbage accrues from more than upgrades,
# too: a manual `docker compose build` on a dev VM, a tag pulled by hand.
# Nothing else on the host reclaims it — agnes-watchdog.sh alerts on
# `/data`, while images and build cache live on the BOOT disk under
# /var/lib/docker, which no probe watches, so the first symptom is a
# failed pull or a wedged daemon. Running before the pulls is what makes
# this self-healing on an already-full disk: the tick frees the
# superseded image, then fetches the new one.
#
# Scope is intentionally conservative:
#   * `image prune -f` (no -a) removes DANGLING images only — the previous
#     :stable that lost its tag when the new digest landed. Tagged images
#     stay, including a data app's runtime image that happens to have no
#     container running right now (src/data_apps/spec.py::build_container_spec).
#   * `builder prune` reclaims BuildKit cache, which `image prune` cannot
#     see at all; `until=168h` keeps a week of warm cache so a local
#     rebuild on a dev VM stays fast.
# Both are best-effort: `|| true` keeps a docker hiccup — or an older
# daemon with no `builder` subcommand — from aborting the tick under
# `set -e` and blocking the upgrade (and the self-update) behind it.
docker image prune -f >/dev/null 2>&1 || true
docker builder prune -f --filter until=168h >/dev/null 2>&1 || true

_image_repo() {
    local ref="${1%@*}"
    case "${ref##*/}" in
        *:*) ref="${ref%:*}" ;;
    esac
    printf '%s' "$ref"
}

_normalize_image_ref() {
    local ref="${1#index.docker.io/}"
    ref="${ref#docker.io/}"
    ref="${ref#library/}"
    case "$ref" in
        *@*) printf '%s@%s' "$(_image_repo "$ref")" "${ref##*@}" ;;
        *)
            case "${ref##*/}" in
                *:*) printf '%s' "$ref" ;;
                *) printf '%s:latest' "$ref" ;;
            esac
            ;;
    esac
}

_local_image_id() {
    local ref="$1"
    case "$ref" in
        *@*)
            docker image ls --digests --no-trunc --format '{{.Repository}}@{{.Digest}} {{.ID}}' "$(_image_repo "$ref")" \
              | awk -v r="$ref" '$1 == r {print $2}'
            ;;
        *)
            docker image ls -q --no-trunc "$ref"
            ;;
    esac
}

_env_snapshot_values() {
    sed -n -E "s/^[[:space:]]*(export[[:space:]]+)?($1)[[:space:]]*=[[:space:]]*//p" \
      | sed -E -e 's/[[:space:]]+$//' -e 's/^"(.*)"$/\1/' -e "s/^'(.*)'\$/\1/"
}

_snapshot_app_images() {
    local snapshot repos tags repo tag
    snapshot="$(cat)" || return 1
    repos="$(_env_snapshot_values 'AGNES_IMAGE_REPO' <<< "$snapshot" | sed 's|^$|ghcr.io/keboola/agnes-the-ai-analyst|')" || return 1
    tags="$(_env_snapshot_values 'AGNES_TAG' <<< "$snapshot" | sed 's|^$|stable|')" || return 1
    [ -n "$repos" ] || repos="ghcr.io/keboola/agnes-the-ai-analyst"
    [ -n "$tags" ] || tags="stable"
    while IFS= read -r repo; do
        while IFS= read -r tag; do
            printf '%s:%s\n' "$repo" "$tag"
        done <<< "$tags"
    done <<< "$repos"
}

_mentions_image_ref() {
    local escaped
    escaped="$(printf '%s' "$1" | sed 's/[][\.*^$(){}?+|/]/\\&/g')"
    grep -qE "(^|[^A-Za-z0-9._/:@-])${escaped}([^A-Za-z0-9._-]|$)"
}

remove_superseded_images() {
    local env_snapshot active_env configured gc_targets in_use keep_ids protected ref id repo line img_ref img_id
    local -a configured_refs gc_refs
    env_snapshot="$(cat /opt/agnes/.env 2>/dev/null)" || return 0
    active_env="$(grep -v '^[[:space:]]*#' <<< "$env_snapshot" || true)"
    [ -z "$(_env_snapshot_values 'KAI_SANDBOX_IMAGES' <<< "$active_env" | tr -d '{}[:space:]')" ] || return 0
    grep -qE '^[[:space:]]*(export[[:space:]]+)?[A-Z0-9_]+_IMAGES?[[:space:]]*:' <<< "$env_snapshot" && return 0
    configured="$(_env_snapshot_values '[A-Z0-9_]+_IMAGE' <<< "$env_snapshot" \
      && _snapshot_app_images <<< "$env_snapshot")" || return 0
    gc_targets="$(_env_snapshot_values 'KAI_AGENT_IMAGE|DISPATCHER_IMAGE' <<< "$env_snapshot")" || return 0
    mapfile -t configured_refs <<< "$IMAGE"$'\n'"$configured"
    mapfile -t gc_refs <<< "$IMAGE"$'\n'"$gc_targets"
    in_use="$(docker ps -a -q | xargs -r docker inspect -f '{{.Image}}')" || return 0
    keep_ids=""
    protected=""
    for ref in "${configured_refs[@]}" "${gc_refs[@]}"; do
        case "$ref" in *'$'* | *'#'* | *[[:space:]]*) return 0 ;; esac
    done
    for ref in "${configured_refs[@]}"; do
        [ -n "$ref" ] || continue
        if id="$(docker image inspect -f '{{.Id}}' "$ref" 2>&1)"; then
            keep_ids+="$id"$'\n'
        else
            case "$id" in *"No such image"*) ;; *) return 0 ;; esac
        fi
        ref="$(_normalize_image_ref "$ref")"
        protected+="$ref"$'\n'
        id="$(_local_image_id "$ref")" || return 0
        keep_ids+="$id"$'\n'
    done
    for ref in "${gc_refs[@]}"; do
        [ -n "$ref" ] || continue
        repo="$(_image_repo "$ref")"
        while IFS= read -r line; do
            img_ref="${line% *}"
            img_id="${line##* }"
            case "$img_ref" in *"<none>"*) continue ;; esac
            grep -qxF "$img_ref" <<< "$protected" && continue
            _mentions_image_ref "$img_ref" <<< "$active_env" && continue
            grep -qxF "$img_id" <<< "$in_use" && continue
            grep -qxF "$img_id" <<< "$keep_ids" && continue
            [ "$(docker image inspect -f '{{len .RepoTags}}' "$img_id" 2>/dev/null)" = 1 ] || continue
            docker image rm "$img_id" >/dev/null 2>&1 \
              && logger -t agnes-auto-upgrade "removed superseded image $img_ref"
        done < <(docker image ls --no-trunc --format '{{.Repository}}:{{.Tag}} {{.ID}}' "$repo")
    done
}

remove_superseded_images || true

# Refresh the bind-mounted config files (compose overlays + Caddyfile) on
# every tick. Without this, an image-only change is fine, but a change to
# the Caddyfile or any compose overlay (e.g. a new bind mount, a route,
# an env_file path) only lands on VMs that get a fresh `startup.sh` boot
# — leaving long-uptime VMs running the new image against stale config.
# Confirmed live on 2026-05-05 when a Caddyfile change adding a
# `data:/srv:ro` mount + a new `forward_auth` + `file_server` route for
# parquet downloads landed in main but stayed inert on running VMs
# because auto-upgrade only watched image digests.
#
# The files come from /opt/agnes-host/ inside the pinned release image —
# the same artifact contract the boot startup script extracts (see the
# Dockerfile's /opt/agnes-host layer) — replacing the previous
# unauthenticated fetch of the source repo's raw main branch:
#   * Version pin: the image tag is the single pin for the image AND the
#     host artifacts it runs against; a main-branch fetch silently broke
#     that pin (config could run ahead of, or outlive, the image).
#   * Private repo / egress: the container registry is the only external
#     dependency left — the refresh keeps working when the source repo
#     is private or the host's egress is restricted.
# Every step is best-effort with the same posture the fetch had: atomic
# copy-then-rename per file, so a registry blip, a missing extract
# container, or an image predating /opt/agnes-host degrades to "stale
# config + WARN in syslog", never a truncated compose file.
#
# Hash the refreshed tree to detect content drift; treat it as "trigger
# recreate" alongside an image digest change.
hash_config_files() {
  # docker-compose.gcp-logging.yml is hashed here too (even though it is NOT
  # in agnes_release_config_files, which are fetched unconditionally) so an overlay-only
  # refresh triggers a recreate and actually lands on running containers.
  # Absent on non-GCE hosts it contributes a stable "missing" line, so it
  # never causes spurious drift there. The .gcp-logging-ok probe marker is
  # hashed for the same reason: arming or disarming the overlay (see the
  # probe below) must count as config drift, or the recreate that actually
  # moves containers between log drivers would wait for some unrelated
  # change. The marker only transitions when a probe runs, and a probe only
  # runs when the marker is absent — so this cannot flap.
  agnes_config_hash /opt/agnes docker-compose.gcp-logging.yml .gcp-logging-ok
}

# Pull the pinned tag BEFORE creating the extract container, so the
# artifacts refreshed this tick come from the image a recreate below
# would actually run (`docker create` only ever reads the local store).
# Best-effort: a failed pull falls back to the locally available image —
# the tick-level equivalent of the old fetch's network-blip fallback.
docker pull "$IMAGE" >/dev/null 2>&1 \
  || logger -t agnes-auto-upgrade "WARN: docker pull $IMAGE failed — refreshing host artifacts from the locally available image"
CHAT_PROVIDER=$(printf '%s' "$CHAT_PROVIDER" | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')
PROVIDER_ERROR=""
if [ -z "$CHAT_PROVIDER" ]; then
    if ! CHAT_PROVIDER=$(docker run --rm --network none -i \
        --mount "type=bind,src=$STATE_DIR,dst=$STATE_DIR,readonly" \
        --entrypoint python "$IMAGE" - "$STATE_DIR/instance.yaml" 2>/dev/null <<'PY'
import sys
from pathlib import Path

def refuse(reason):
    print(reason)
    sys.exit(1)

try:
    import yaml
except ImportError:
    refuse("dependency")

path = Path(sys.argv[1])
try:
    document = yaml.safe_load(path.read_text())
except FileNotFoundError:
    if path.is_symlink():
        refuse("unreadable")
    document = None
except OSError:
    refuse("unreadable")
except (yaml.YAMLError, UnicodeError):
    refuse("invalid")

if document is None:
    document = {}
if not isinstance(document, dict):
    refuse("invalid")
chat = document.get("chat")
if chat is None:
    chat = {}
if not isinstance(chat, dict):
    refuse("invalid")
provider = chat.get("provider")
if provider is None:
    provider = ""
if not isinstance(provider, str):
    refuse("invalid")
provider = provider.strip()
if provider and provider not in {"docker", "kai-agent"}:
    refuse("unsupported")
print(provider or "kai-agent")
PY
    ); then
        PROVIDER_ERROR="$CHAT_PROVIDER"
        [ -n "$PROVIDER_ERROR" ] || PROVIDER_ERROR=runtime
    fi
fi
if [ -z "$PROVIDER_ERROR" ]; then
    case "$CHAT_PROVIDER" in docker|kai-agent) ;; *) PROVIDER_ERROR=unsupported ;; esac
fi
if [ -n "$PROVIDER_ERROR" ]; then
    case "$PROVIDER_ERROR" in
        dependency) PROVIDER_ERROR="application image is missing the PyYAML dependency; restore the supported application image" ;;
        unreadable) PROVIDER_ERROR="writable instance.yaml is unreadable; verify the state mount and application-user read permissions" ;;
        invalid) PROVIDER_ERROR="writable instance.yaml is invalid; correct its YAML mapping and chat.provider string" ;;
        unsupported) PROVIDER_ERROR="chat provider is unsupported; set the deployment pin or writable chat.provider to docker or kai-agent" ;;
        *) PROVIDER_ERROR="provider runtime could not start; verify the pinned application image, Docker daemon and read-only state mount" ;;
    esac
    send_rollout_alert "agnes-auto-upgrade: $PROVIDER_ERROR; keeping the running release"
    exit 1
fi

EXTRACT_CID=$(docker create "$IMAGE" 2>/dev/null || true)
if [ -n "$EXTRACT_CID" ]; then
  # The container lives until the end of the tick — the self-update at
  # the bottom extracts from the same one.
  trap 'docker rm -f "$EXTRACT_CID" >/dev/null 2>&1 || true' EXIT
else
  logger -t agnes-auto-upgrade "WARN: cannot create an extract container from $IMAGE — keeping existing host config artifacts"
fi

# extract_host_artifact <path-under-/opt/agnes-host/> <destination>
# Atomic copy-then-rename; any failure leaves the destination untouched
# and returns non-zero (callers decide whether that deserves a WARN).
extract_host_artifact() {
  local src="$1" dest="$2"
  [ -n "$EXTRACT_CID" ] || return 1
  if docker cp "$EXTRACT_CID:/opt/agnes-host/$src" "$dest.new" >/dev/null 2>&1; then
    mv -f "$dest.new" "$dest"
    return 0
  fi
  rm -f "$dest.new"
  return 1
}

prepare_native_sidecar() {
    local probe_service=app
    [ "$ROLE_SPLIT" = "1" ] && probe_service=gateway
    if ! docker compose ${PROFILE_ARGS[@]+"${PROFILE_ARGS[@]}"} up -d --no-deps --wait --wait-timeout "$READYZ_POLL_TIMEOUT" apps-runner; then
        send_rollout_alert "agnes-auto-upgrade: apps-runner did not become ready; serving gateway and api replicas were not replaced"
        return 1
    fi
    if ! docker compose ${PROFILE_ARGS[@]+"${PROFILE_ARGS[@]}"} run --rm --no-deps -T "$probe_service" python -c 'import asyncio, os, sys; from dataclasses import replace; from app.chat.config import load_chat_config; from app.secrets import _state_dir; from app.main import _chat_docker_sandbox_ok; os.environ.pop("TESTING", None); config = replace(load_chat_config(_state_dir() / "instance.yaml"), enabled=True); sys.exit(0 if asyncio.run(_chat_docker_sandbox_ok(config)) else 1)'; then
        send_rollout_alert "agnes-auto-upgrade: configured sandbox or apps-runner is not ready; verify its image, Docker socket access and immutable identity support before adopting the gateway"
        return 1
    fi
}

RESOLVER="/opt/agnes/scripts/ops/agnes-compose-file.sh"
if [ -n "$EXTRACT_CID" ]; then
    mkdir -p "$(dirname "$RESOLVER")"
  extract_host_artifact scripts/ops/agnes-compose-file.sh "$RESOLVER" \
    || logger -t agnes-auto-upgrade "WARN: failed to extract scripts/ops/agnes-compose-file.sh from $IMAGE — keeping existing $RESOLVER"
fi
if [ ! -f "$RESOLVER" ]; then
  logger -t agnes-auto-upgrade "ERROR: $RESOLVER missing (fetch failed?) — skipping this tick; the stack is left exactly as it is"
  exit 0
fi
# shellcheck source=./agnes-compose-file.sh
. "$RESOLVER"
if ! command -v agnes_release_config_files >/dev/null 2>&1; then
  logger -t agnes-auto-upgrade "ERROR: $RESOLVER predates agnes_release_config_files and could not be refreshed from $IMAGE — skipping this tick; the stack is left exactly as it is"
  exit 0
fi
if [ -n "$EXTRACT_CID" ]; then
  for f in $(agnes_release_config_files); do
    mkdir -p "/opt/agnes/$(dirname "$f")"
    extract_host_artifact "$f" "/opt/agnes/$f" \
      || logger -t agnes-auto-upgrade "WARN: failed to extract $f from $IMAGE — keeping existing /opt/agnes/$f"
  done
fi
RELEASE_CONFIG_HASH=$(agnes_config_hash /opt/agnes)
CONFIG_HASH_FILE="${STATE_DIR}/config-hash"
publish_config_hash() {
  { printf '%s\n' "$RELEASE_CONFIG_HASH" > "$CONFIG_HASH_FILE.new"; } 2>/dev/null \
    && chmod 0644 "$CONFIG_HASH_FILE.new" \
    && mv -f "$CONFIG_HASH_FILE.new" "$CONFIG_HASH_FILE" \
    || logger -t agnes-auto-upgrade "WARN: could not write $CONFIG_HASH_FILE — /api/version keeps reporting the previous config_hash"
}

KAI_E2B_KEY_SYNC=/opt/agnes/scripts/ops/agnes-kai-e2b-key-sync.sh
if [ -n "$EXTRACT_CID" ]; then
  mkdir -p "$(dirname "$KAI_E2B_KEY_SYNC")"
  extract_host_artifact scripts/ops/agnes-kai-e2b-key-sync.sh "$KAI_E2B_KEY_SYNC" \
    && chmod 0755 "$KAI_E2B_KEY_SYNC" \
    || logger -t agnes-auto-upgrade "WARN: failed to refresh agnes-kai-e2b-key-sync.sh from $IMAGE -- keeping existing"
fi

COMPUTERS_HOST=/opt/agnes/scripts/ops/agnes-computers-host.sh
if [ -n "$EXTRACT_CID" ]; then
  mkdir -p "$(dirname "$COMPUTERS_HOST")"
  extract_host_artifact scripts/ops/agnes-computers-host.sh "$COMPUTERS_HOST" \
    && chmod 0755 "$COMPUTERS_HOST" \
    || logger -t agnes-auto-upgrade "WARN: failed to refresh agnes-computers-host.sh from $IMAGE -- keeping existing"
fi

# Data-app subdomains: re-apply the wiring the BOOT script does, because the
# Caddyfile it wired was just re-fetched pristine by the loop above. Without
# this, a VM with a data-app subdomain base lost its `*.<base>` vhost and its
# `on_demand_tls` block on the first tick after boot, and the recreate below
# then served a Caddy that could reach no hosted app at all — hosted apps are
# refused on the main origin by default, so their own origin is the only
# supported way to reach them. Boot script and upgrade tick must both do this,
# exactly as both already mirror `--profile apps`.
#
# The block between the markers is byte-identical to the one in
# `startup-script.sh.tpl` — `tests/test_startup_data_apps_toggle.py` asserts
# that, and `tests/test_caddyfile_apps_subdomain_docker.py` runs it through
# Caddy's own parser. Keep them in sync by editing both.
#
# Placed BEFORE `hash_config_files` so the drift hash describes the file Caddy
# will actually load. That is also what makes the base converge in both
# directions without a reboot: adding or clearing APPS_SUBDOMAIN_BASE in .env
# changes the hash, and the resulting recreate is what puts it into effect.
APP_DIR=/opt/agnes
APPS_SUBDOMAIN_BASE="$(_env_get APPS_SUBDOMAIN_BASE)"
# The vhost fragment normally arrives with the boot-time image extract. Refresh
# it here too, so a VM whose last boot predates the fragment picks it up within
# a tick instead of waiting for a reboot (the block below warns and no-ops
# while it is absent, leaving the pristine Caddyfile untouched).
#
# Same source as every other host artifact above: /opt/agnes-host/ inside the
# PINNED image (the Dockerfile copies deploy/caddy/Caddyfile.apps-subdomain to
# the top level of that tree, which is why the extract path has no directory
# component). It is deliberately NOT in CONFIG_FILES — only a VM with a
# subdomain base has any use for it, and its content reaches the drift hash
# anyway through the Caddyfile the wiring block below rewrites.
#
# Guarded on EXTRACT_CID exactly like the CONFIG_FILES loop: no extract
# container means the tick already WARNed once at creation time and every
# artifact keeps its existing on-disk copy.
if [ -n "$APPS_SUBDOMAIN_BASE" ] && [ -n "$EXTRACT_CID" ]; then
  extract_host_artifact Caddyfile.apps-subdomain "$APP_DIR/Caddyfile.apps-subdomain" \
    || logger -t agnes-auto-upgrade "WARN: failed to extract Caddyfile.apps-subdomain from $IMAGE — keeping existing"
fi
# --- apps-subdomain-caddy begin (extracted + executed by tests/test_caddyfile_apps_subdomain_docker.py) ---
# Data-app subdomains: Caddy vhost + per-app certificates
# Hosted apps are refused on the main origin (they run user-authored JS that
# would otherwise be same-origin with /api), so they are only reachable once
# Caddy terminates TLS for *.$APPS_SUBDOMAIN_BASE.
#
# Certificates are issued PER HOSTNAME on first request (on-demand, HTTP-01),
# not as one wildcard: a wildcard can only be validated over DNS-01, which
# would put a DNS-zone write credential on this very host — the host that runs
# user-authored app code. Issuance is gated by the `ask` endpoint below, so a
# stranger cannot drive ACME by requesting made-up names.
#
# Only when a base is configured: `*.` with an empty value is a site address
# Caddy refuses to parse, taking the PRIMARY site down with it — the same way
# an empty DOMAIN_ALIAS once did.
if [ -f "$APP_DIR/Caddyfile" ] && [ "$(head -n 1 "$APP_DIR/Caddyfile")" != "{" ]; then
    APPS_WIRED=""
    if [ -n "$APPS_SUBDOMAIN_BASE" ]; then
        if [ -f "$APP_DIR/Caddyfile.apps-subdomain" ]; then
            APPS_WIRED=1
        else
            echo "WARN: Caddyfile.apps-subdomain missing from the image — data apps will not be reachable on *.$APPS_SUBDOMAIN_BASE" >&2
        fi
    fi
    {
        printf '{\n\tlog default {\n\t\toutput stderr\n\t\tformat filter {\n\t\t\twrap json\n\t\t\trequest>headers>Cf-Access-Jwt-Assertion replace REDACTED\n\t\t}\n\t}\n'
        if [ -n "$APPS_WIRED" ]; then
            printf '\ton_demand_tls {\n\t\task http://app:8000/api/data-apps-tls-check\n\t}\n'
        fi
        printf '}\n\n'
        cat "$APP_DIR/Caddyfile"
        if [ -n "$APPS_WIRED" ]; then
            printf '\n'
            cat "$APP_DIR/Caddyfile.apps-subdomain"
        fi
    } > "$APP_DIR/.Caddyfile.new" && mv "$APP_DIR/.Caddyfile.new" "$APP_DIR/Caddyfile"
    if [ -n "$APPS_WIRED" ]; then
        echo "INFO: data-app subdomains wired for *.$APPS_SUBDOMAIN_BASE (per-app certs via on-demand TLS)"
    fi
fi
# --- apps-subdomain-caddy end ---

# docker-compose.gcp-logging.yml is placement-driven: deliberately NOT in
# CONFIG_FILES (those are refreshed unconditionally). It must exist ONLY
# where the deploy layer placed it -- the overlay-append further down gates
# on its presence plus the driver-probe marker (see below), and its gcplogs
# driver needs the GCE metadata server, so a non-GCE host must never
# acquire it. But once present it still has to track the image: if a
# service is dropped from the base compose (e.g. ws-gateway) while a stale
# gcp-logging.yml keeps referencing it, the merged project becomes invalid
# and every `docker compose` below fails (pull, config, up) -- which
# silently strands the VM on its cached image. So refresh it in place, but
# only when it already exists.
if [ -f /opt/agnes/docker-compose.gcp-logging.yml ]; then
  extract_host_artifact docker-compose.gcp-logging.yml /opt/agnes/docker-compose.gcp-logging.yml \
    || logger -t agnes-auto-upgrade "WARN: failed to refresh docker-compose.gcp-logging.yml from $IMAGE -- keeping existing"
  GCP_OVERLAY_AFTER=$(sha256sum /opt/agnes/docker-compose.gcp-logging.yml 2>/dev/null | cut -d" " -f1)
  # A probe verdict is about ONE pipeline. When the overlay's content
  # changes under a marker armed for the previous one, that verdict is
  # stale, not inherited — and the tick below re-probes only a marker-LESS
  # overlay, so without this the gate engages a pipeline nothing verified.
  # Exactly how the fleet ended up forwarding to an Ops Agent that was not
  # installed yet: no outage (the fluentd driver connects asynchronously),
  # just every log line into a socket with no listener. Conditional on the
  # content really changing — clearing unconditionally would re-probe every
  # tick and, because the marker is hashed as config, churn a recreate
  # every five minutes.
  # Compare the marker's OWN stamp against the overlay on disk, not this
  # tick's before/after. The before/after form cannot fire on the rollout
  # that introduces it: this script replaces itself at the END of a tick,
  # so the PREVIOUS version refreshes the overlay (keeping the marker) and
  # this version's first run five minutes later already sees
  # before == after — the stale verdict survives exactly the upgrade it
  # was meant to catch (Devin Review on #2057). Stamped markers are
  # written by agnes_gcp_logging_probe; an empty one from an older image
  # never matches, so such a VM re-probes once and is stamped from then on.
  if [ -n "$GCP_OVERLAY_AFTER" ] && [ -f /opt/agnes/.gcp-logging-ok ] \
     && [ "$(cat /opt/agnes/.gcp-logging-ok 2>/dev/null)" != "$GCP_OVERLAY_AFTER" ]; then
    rm -f /opt/agnes/.gcp-logging-ok
    logger -t agnes-auto-upgrade "the probe marker was armed for a different docker-compose.gcp-logging.yml — clearing it so the current pipeline is verified before it is engaged"
  fi
fi

# Self-update: extract *this* script too (shipped at the TOP level of
# /opt/agnes-host/, unlike its scripts/ops/ home in the repo — see the
# Dockerfile's chmod 0755 list). Without this, the very fix that lets
# auto-upgrade track host artifacts would itself never land on running
# VMs — a self-perpetuating "old script" problem. Atomic via .new + mv
# (the running bash keeps reading its old inode); chmod before the
# rename. The next tick (5 min later) runs the new logic. Any failure —
# no extract container, an image predating the artifact — leaves the
# existing script in place.
if [ -n "$EXTRACT_CID" ] && \
   docker cp "$EXTRACT_CID:/opt/agnes-host/agnes-auto-upgrade.sh" \
     /usr/local/bin/agnes-auto-upgrade.sh.new >/dev/null 2>&1; then
  if ! cmp -s /usr/local/bin/agnes-auto-upgrade.sh.new \
                /usr/local/bin/agnes-auto-upgrade.sh; then
    chmod +x /usr/local/bin/agnes-auto-upgrade.sh.new
    mv -f /usr/local/bin/agnes-auto-upgrade.sh.new \
          /usr/local/bin/agnes-auto-upgrade.sh
    logger -t agnes-auto-upgrade "self-update: replaced /usr/local/bin/agnes-auto-upgrade.sh"
  else
    rm -f /usr/local/bin/agnes-auto-upgrade.sh.new
  fi
else
  rm -f /usr/local/bin/agnes-auto-upgrade.sh.new
fi

# The sibling timer's script, same problem and same remedy. The rotator runs
# from /usr/local/bin/agnes-tls-rotate.sh, which only the BOOT script ever
# installs — so a fix to it waited for a reboot while every compose overlay
# and the shared resolver landed within five minutes. That asymmetry is what
# scripts/ops/agnes-compose-file.sh's own header calls out as the thing to
# avoid, and it is load-bearing here: the rotator recreates the stack, so a
# stale copy keeps recreating it from a stale overlay chain.
# Deliberately NOT in CONFIG_FILES — those are hashed as container config and
# a host-script change must not trigger a container recreate. Atomic .new +
# mv exactly as above; the daily timer picks up the new inode on its next
# fire, and any failure leaves the installed script untouched.
if [ -n "$EXTRACT_CID" ] && \
   docker cp "$EXTRACT_CID:/opt/agnes-host/agnes-tls-rotate.sh" \
     /usr/local/bin/agnes-tls-rotate.sh.new >/dev/null 2>&1; then
  if ! cmp -s /usr/local/bin/agnes-tls-rotate.sh.new \
                /usr/local/bin/agnes-tls-rotate.sh; then
    chmod +x /usr/local/bin/agnes-tls-rotate.sh.new
    mv -f /usr/local/bin/agnes-tls-rotate.sh.new \
          /usr/local/bin/agnes-tls-rotate.sh
    logger -t agnes-auto-upgrade "replaced /usr/local/bin/agnes-tls-rotate.sh"
  else
    rm -f /usr/local/bin/agnes-tls-rotate.sh.new
  fi
else
  rm -f /usr/local/bin/agnes-tls-rotate.sh.new
fi

# Source the single shared resolver (scripts/ops/agnes-compose-file.sh —
# just refreshed above as part of CONFIG_FILES) here, AFTER the artifact
# refresh so a Caddyfile or gcp-logging overlay that just landed THIS tick
# is reflected immediately, not on the next one, and BEFORE
# hash_config_files so the probe below can arm its marker inside this
# tick's drift window.
#
# Sourced by absolute path, and its absence ends the tick rather than
# being worked around. Two situations produce an absent resolver: the
# extraction above could not deliver it on the tick that first needs it
# (registry unreachable, or the pinned image predates this file), or a
# harness relocated the tree. Neither is worth improvising through —
# every overlay decision below, TLS included, comes from this file, so a
# partial run would recreate the stack from a half-known overlay set.
# Skipping costs one tick; the timer comes back in five minutes.
RESOLVER="/opt/agnes/scripts/ops/agnes-compose-file.sh"
if [ ! -f "$RESOLVER" ]; then
  logger -t agnes-auto-upgrade "ERROR: $RESOLVER missing (fetch failed?) — skipping this tick; the stack is left exactly as it is"
  exit 0
fi
# shellcheck source=./agnes-compose-file.sh
. "$RESOLVER"

# Defense in depth, in two generations. #1557: an unauthorized gcplogs
# driver could not initialize and Docker refuses to START a container whose
# log driver fails — app/scheduler stuck in `created`, 9 minutes of 502.
# The pipeline forwards asynchronously now, so that failure mode is gone;
# what the marker still prevents is the quiet one, engaging an overlay whose
# collector is not there and losing every line. The resolver's
# agnes_gcp_logging_active gate requires the shared probe marker
# (/opt/agnes/.gcp-logging-ok) next to the overlay file; the boot startup
# script writes it after its own probe, and this tick re-probes whenever
# the overlay sits there marker-less (a collector that has just come up, an
# overlay that materialized mid-life, an overlay whose content changed
# under an older verdict — see the refresh above) so the
# VM converges within 5 minutes and without a reboot. An existing marker is
# trusted for the life of the boot disk — re-probing every tick would let a
# single metadata-server blip disarm the overlay and churn two recreates.
# Runs BEFORE hash_config_files below so a marker transition counts as
# config drift on THIS tick and the recreate that actually switches log
# drivers happens now, not after some unrelated change.
if [ -f /opt/agnes/docker-compose.gcp-logging.yml ] && [ ! -f /opt/agnes/.gcp-logging-ok ]; then
  if agnes_gcp_logging_probe /opt/agnes "$IMAGE"; then
    logger -t agnes-auto-upgrade "Cloud Ops Agent is receiving on 127.0.0.1:24224 — arming the Cloud Logging overlay"
    if [ -f /opt/agnes/docker-compose.kai-agent.yml ]; then
      agnes_kai_overlay_adopt_gcp_logging /opt/agnes \
        || logger -t agnes-auto-upgrade "WARN: kai-agent engine logs stay on the local json-file driver — could not add the Cloud Logging driver to docker-compose.kai-agent.yml"
    fi
  else
    logger -t agnes-auto-upgrade "WARN: docker-compose.gcp-logging.yml is present but nothing is listening on 127.0.0.1:24224 (is the Cloud Ops Agent installed and running? it is installed by the boot startup script, so a VM that has not rebooted since enable_gcp_logging landed will not have it) — leaving the Cloud Logging overlay disabled rather than forwarding every line into a socket nobody reads"
  fi
fi

CONFIG_AFTER=$(hash_config_files)

RESOLVED_COMPOSE_FILE=$(agnes_resolve_compose_file /opt/agnes "$STATE_DIR")

# Reconcile the .env candidate against the authoritative state, rather
# than picking one of the two wholesale. The overlays the resolver decides
# on (base/prod/postgres/host-mount/tls/gcp-logging) come from it and only
# from it, so a backend flip is durable in BOTH directions without a
# reboot: agnes-state-applier.sh rewrites instance.yaml and moves the
# side-car but never touches .env, and a stale .env used to bring the stack
# up without the postgres container (or, after a migration back to DuckDB,
# with one the persisted state no longer wants). Everything else the
# candidate carries is preserved in place — docker-compose.dispatcher.yml
# from startup-script.sh.tpl, an operator's m-tier
# docker-compose.mtier.yml — because this script cannot know what the
# deploy layer added and must not delete it. See
# agnes_compose_file_reconcile for why each half matters.
RECONCILED_COMPOSE_FILE=$(agnes_compose_file_reconcile "$RESOLVED_COMPOSE_FILE" "${COMPOSE_FILE:-}")
if [ -n "${COMPOSE_FILE:-}" ] && [ "$RECONCILED_COMPOSE_FILE" != "$COMPOSE_FILE" ]; then
    MISSING_OVERLAYS=$(agnes_compose_file_missing "$RESOLVED_COMPOSE_FILE" "$COMPOSE_FILE")
    logger -t agnes-auto-upgrade "WARN: /opt/agnes/.env COMPOSE_FILE ($COMPOSE_FILE) disagrees with the authoritative state (missing: ${MISSING_OVERLAYS:-none}) -- using the reconciled list ($RECONCILED_COMPOSE_FILE) so the stack stays consistent without a reboot"
fi
export COMPOSE_FILE="$RECONCILED_COMPOSE_FILE"

# `-s` (size > 0) instead of `-f` — guards against the corner case where
# rotate.sh wrote a 0-byte cert and exited (or got SIGKILLed mid-write).
# Bringing up the tls profile against an empty cert would just crash
# Caddy on start; better to fall back to plain :8000 until rotate
# regenerates real bytes. Same `-s` rule for Caddyfile: without it (or
# with an empty one) the caddy service crash-loops while the tls overlay
# has already closed :8000 — net effect is "app unreachable". Skipping
# the overlay keeps the app on plain :8000 until config lands. Uses the
# same test as agnes_resolve_compose_file above (agnes_tls_active) so the
# `--profile tls` flag and the compose-file overlay never disagree.
if agnes_tls_active /opt/agnes "$STATE_DIR"; then
    PROFILE_ARGS+=( --profile tls )
elif [ -s "$STATE_DIR/certs/fullchain.pem" ] && [ -s "$STATE_DIR/certs/privkey.pem" ]; then
    logger -t agnes-auto-upgrade "WARN: certs present but Caddyfile missing/empty — skipping tls overlay"
fi

# Data apps: append `--profile apps` so the apps-runner sidecar keeps running
# across upgrade ticks. Must be a flag (mirrors the startup script): once
# `--profile tls` is in PROFILE_ARGS the COMPOSE_PROFILES env var is ignored, so
# relying on it would silently drop the sidecar on the default TLS instance.
APPS_PROFILE_WANTED=0
case "$DATA_APPS_ENABLED" in
  1|true|TRUE|yes|on) APPS_PROFILE_WANTED=1 ;;
esac
# Same sidecar, second consumer: chat.provider=docker. Dropping the profile
# here would stop the sandbox runner on the next tick and 503 every chat
# session on a VM whose chat was fine a moment earlier.
[ "$CHAT_PROVIDER" = "docker" ] && APPS_PROFILE_WANTED=1
# Third consumer: the kai-agent engine's local Docker sandbox backend. Its
# E2B-compatible gateway lives in the same sidecar, and the startup script
# writes the gateway key into .env only for that backend — so the key's
# presence is the enablement signal, exactly like AGNES_DATA_APPS_ENABLED.
[ -n "$(_env_get KAI_SANDBOX_GATEWAY_KEY)" ] && APPS_PROFILE_WANTED=1
# Guard the append: COMPOSE_PROFILES in .env is already folded into flags
# above, so a VM carrying `apps` there would otherwise get it twice.
if [ "$APPS_PROFILE_WANTED" = "1" ] && [[ " ${PROFILE_ARGS[*]-} " != *" apps "* ]]; then
    PROFILE_ARGS+=( --profile apps )
fi

# Chat egress proxy: same flag-not-COMPOSE_PROFILES rule, derived from the
# configured mode through the shared gate (sourced above) so this tick can
# never disagree with the boot script — or with the app, which reads its
# ChatConfig from the same instance.yaml. Without the profile every `docker
# compose up -d` below simply ignores the sidecar, which is how an exited
# proxy stayed down and unnoticed while sandboxes lost all egress (#1250).
if agnes_chat_egress_allowlist_active "$STATE_DIR" \
    && [[ " ${PROFILE_ARGS[*]-} " != *" chat-docker-egress "* ]]; then
    PROFILE_ARGS+=( --profile chat-docker-egress )
fi

# --scale extraction-worker=N (TCRD-296 gap #76): threaded through every
# BARE `docker compose up -d` below (the ones that recreate the whole
# resolved stack, not a single named service) so a routine recreate never
# silently collapses a multi-replica extraction lane back to one container
# — `up -d` with no `--scale` re-asserts a service's default replica count.
# Gated on the FINAL, reconciled COMPOSE_FILE (set above) actually carrying
# the overlay: passing --scale for a service the resolved compose config
# doesn't define errors "no such service".
SCALE_ARGS=()
if [[ ":$COMPOSE_FILE:" == *":docker-compose.extraction.yml:"* ]]; then
    SCALE_ARGS=( --scale "extraction-worker=${EXTRACTION_WORKER_REPLICAS:-1}" )
fi

# gcplogs overlay — ships container stdout/stderr to GCP Cloud Logging.
# Gated on file presence (the file is baked into the image but PLACED only
# by the GCE deploy layer's startup script, and it is NOT in CONFIG_FILES)
# plus the .gcp-logging-ok driver-probe marker (see the probe above). On
# non-GCP hosts the file is absent → the overlay is never appended →
# containers stay on the default json-file driver (gcplogs would otherwise
# fail without a GCE metadata server); on GCP hosts whose service account
# lacks roles/logging.logWriter the probe never arms the marker, so a
# recreate cannot detonate on an unauthorized driver (#1557). Folded into
# RESOLVED_COMPOSE_FILE above (the same agnes_gcp_logging_active gate, done
# once in agnes_resolve_compose_file) — nothing left to do here.

# (Docker GC runs at the top of the tick — see the prune block above the
# host-artifact refresh — so a full boot disk gets room before either pull.)

# COMPOSE_FILE is exported above; docker compose picks it up automatically.
# `|| …` so a pull failure (registry outage, transient network/auth blip)
# doesn't abort the script under `set -e` BEFORE drift detection runs —
# a pending upgrade whose image was already pulled on a previous tick
# must still be applied from the local store. The warning keeps the
# failure visible in syslog instead of silently masking it.
docker compose pull >/dev/null 2>&1 \
  || logger -t agnes-auto-upgrade "WARN: docker compose pull failed — proceeding with locally available images"

# The data-app RUNTIME image is not a compose service, so the pull above never
# sees it. Without this the first deploy on a host fetches ~1.3 GB inline
# inside the runner's `containers.run`; that pull outlives docker-py's HTTP
# timeout, the daemon tears it down, and the retried `create` raises
# ImageNotFound — a deploy failing over an image that was merely still
# downloading. Pulling it here (not only in the startup script) also means a
# `runtime_image` bump lands on the next tick instead of waiting for a VM
# recreate. Same best-effort posture as the compose pull above.
if [ -n "$DATA_APPS_RUNTIME_IMAGE" ]; then
    case "$DATA_APPS_ENABLED" in
      1|true|TRUE|yes|on)
        docker pull "$DATA_APPS_RUNTIME_IMAGE" >/dev/null 2>&1 \
          || logger -t agnes-auto-upgrade "WARN: could not pre-pull data-app runtime image $DATA_APPS_RUNTIME_IMAGE"
        ;;
    esac
fi

# Same for the kai sandbox image (the engine's docker sandbox backend): not a
# compose service either, so the pull above never sees it. The startup script
# pre-pulls it at boot; pulling here too means a host whose boot-time pull
# failed catches up on the next tick instead of on the first chat (inline,
# inside the gateway's Docker call), and a KAI_SANDBOX_IMAGE bump that reached
# .env lands without waiting for the first chat either. Gated on the gateway
# key like the `apps` profile above; same best-effort posture.
KAI_SANDBOX_IMAGE="$(_env_get KAI_SANDBOX_IMAGE)"
if [ -n "$KAI_SANDBOX_IMAGE" ] && [ -n "$(_env_get KAI_SANDBOX_GATEWAY_KEY)" ]; then
    docker pull "$KAI_SANDBOX_IMAGE" >/dev/null 2>&1 \
      || logger -t agnes-auto-upgrade "WARN: could not pre-pull kai sandbox image $KAI_SANDBOX_IMAGE"
fi

METADATA_HARDEN=/opt/agnes/scripts/ops/agnes-metadata-harden.sh
if [ -n "$EXTRACT_CID" ]; then
    mkdir -p "$(dirname "$METADATA_HARDEN")"
    if extract_host_artifact scripts/ops/agnes-metadata-harden.sh "$METADATA_HARDEN"; then
        chmod 0755 "$METADATA_HARDEN"
    else
        logger -t agnes-auto-upgrade "WARN: failed to extract scripts/ops/agnes-metadata-harden.sh from $IMAGE — keeping existing $METADATA_HARDEN" \
          || echo "WARN: failed to extract scripts/ops/agnes-metadata-harden.sh from $IMAGE" >&2
    fi
fi

# Keep the kai sandbox bridge cut off from the cloud metadata server. The
# startup script installs the DOCKER-USER rule at boot; the rule is bound to
# the network's subnet, so a network recreated since (prune + compose up)
# would sit unprotected until the next boot — re-applying the idempotent
# helper here closes that window within one tick. Same gate as the pull.
if [ -n "$(_env_get KAI_SANDBOX_GATEWAY_KEY)" ] && [ -x /opt/agnes/scripts/ops/agnes-metadata-harden.sh ]; then
    /opt/agnes/scripts/ops/agnes-metadata-harden.sh agnes-kai-sandbox "kai sandbox" >/dev/null 2>&1 \
      || logger -t agnes-auto-upgrade "WARN: kai-sandbox metadata hardening helper failed"
fi

SANDBOX_NETWORKS="agnes-apps"
CHAT_SANDBOX_NETWORK=agnes-apps
if declare -F agnes_chat_docker_network >/dev/null; then
    CHAT_SANDBOX_NETWORK="$(agnes_chat_docker_network "$STATE_DIR")" || CHAT_SANDBOX_NETWORK=agnes-apps
else
    logger -t agnes-auto-upgrade "WARN: $RESOLVER predates agnes_chat_docker_network; hardening agnes-apps only" \
      || echo "WARN: $RESOLVER predates agnes_chat_docker_network; hardening agnes-apps only" >&2
fi
[ "$CHAT_SANDBOX_NETWORK" = agnes-apps ] || SANDBOX_NETWORKS="$SANDBOX_NETWORKS $CHAT_SANDBOX_NETWORK"
if [ -x "$METADATA_HARDEN" ]; then
    for sandbox_network in $SANDBOX_NETWORKS; do
        METADATA_HARDEN_OUTPUT="$("$METADATA_HARDEN" "$sandbox_network" "chat sandbox" 2>&1 >/dev/null)" \
          || METADATA_HARDEN_OUTPUT="${METADATA_HARDEN_OUTPUT}${METADATA_HARDEN_OUTPUT:+
}WARN: chat-sandbox metadata hardening helper failed for $sandbox_network"
        if [ -n "$METADATA_HARDEN_OUTPUT" ]; then
            printf '%s\n' "$METADATA_HARDEN_OUTPUT" | logger -t agnes-auto-upgrade \
              || printf '%s\n' "$METADATA_HARDEN_OUTPUT" >&2
        fi
    done
fi

# Retry the optional kai-agent engine on EVERY tick it is found down, not
# only when drift is detected: an engine that failed at boot (bad image,
# failed migrate) would otherwise stay down until something unrelated about
# the machine changed, because the drift-gated recreate below never fires on
# a no-change tick. Gated on the engine NOT already running — an
# unconditional `up -d kai-agent` would re-run the one-shot migrator (its
# service_completed_successfully dependency) every 5 minutes forever, a
# needless container start + DB connection per tick on a healthy box.
# Targeted at the engine service so this cannot recreate app services and
# bypass the sync-defer guard below; compose brings the engine's own
# dependencies (its postgres + one-shot migrate) with it. Tolerant, same
# posture as the pull above.
if [[ ":$COMPOSE_FILE:" == *":docker-compose.kai-agent.yml:"* ]]; then
    if [ -z "$(docker compose ${PROFILE_ARGS[@]+"${PROFILE_ARGS[@]}"} ps -q --status running kai-agent 2>/dev/null)" ]; then
        docker compose ${PROFILE_ARGS[@]+"${PROFILE_ARGS[@]}"} up -d kai-agent >/dev/null 2>&1 \
            || logger -t agnes-auto-upgrade "WARN: kai-agent engine sidecar failed to start; retrying next tick"
    fi
fi

# The egress proxy gets the same every-tick down-retry, for a sharper reason:
# in allowlist mode it is the sandboxes' only route out, so every session runs
# with no egress while it is down (fail-closed, but broken), and the app only
# re-evaluates its own boot gate on a restart. `restart: unless-stopped` does
# not rescue a process that exited on a config error rather than crashing, and
# the drift-gated recreate below never fires on a quiet box — which together
# are exactly how one container sat Exited for five days (#1250). Gated on the
# profile being active so a non-allowlist VM never names a service its
# resolved compose config does not define.
if [[ " ${PROFILE_ARGS[*]-} " == *" chat-docker-egress "* ]]; then
    if [ -z "$(docker compose ${PROFILE_ARGS[@]+"${PROFILE_ARGS[@]}"} ps -q --status running egress-proxy 2>/dev/null)" ]; then
        docker compose ${PROFILE_ARGS[@]+"${PROFILE_ARGS[@]}"} up -d egress-proxy >/dev/null 2>&1 \
            || logger -t agnes-auto-upgrade "WARN: egress-proxy sidecar failed to start; chat sandboxes have no egress until it does — retrying next tick"
    fi
fi

# The chat sandbox image is the same boot-failure shape, one provider over.
# The boot build is deliberately best-effort (a failed build must not abort a
# VM boot), so a box whose build failed once — daemon not up yet, a transient
# registry error — comes up with the image MISSING, and the app refuses the
# ChatManager without it: every chat route 503s. The drift-gated refresh below
# never fires on a no-change tick, so without this the VM would stay chat-less
# until something unrelated to chat happened to change.
# Gated on the image being ABSENT, for the same reason the engine retry is
# gated on the engine being down: the helper is idempotent, but its no-op path
# still extracts the build context out of the app image, which is not worth
# doing every 5 minutes on a healthy box. A context that legitimately MOVED is
# the drift branch's job — that is the case an image-presence check cannot see.
# The tag mirrors the helper's own default; neither caller passes one.
if [ "$CHAT_PROVIDER" = "docker" ] && [ -x /opt/agnes/scripts/ops/agnes-chat-sandbox-image.sh ]; then
    if ! docker image inspect agnes-chat-sandbox:latest >/dev/null 2>&1; then
        /opt/agnes/scripts/ops/agnes-chat-sandbox-image.sh "$IMAGE" \
            || logger -t agnes-auto-upgrade "WARN: chat sandbox image is missing and the rebuild failed — chat stays disabled; retrying next tick"
    fi
fi

# ---------------------------------------------------------------------------
# Role-split (m-tier) rolling-recreate support (spec §3.8/§3.9).
#
# list_api_replicas: the resolved compose config (COMPOSE_FILE +
# COMPOSE_PROFILES, both sourced from /opt/agnes/.env above) defines
# dedicated `worker` + `gateway` services alongside 2+ named api-replica
# services (api1, api2, ...) only for a role-split topology — the exact
# shape docker-compose.mtier.yml ships. `docker compose config --services`
# already filters by active profiles the same way `up` does, so an
# operator opts into this path purely via .env, no change to how this
# script invokes `docker compose` elsewhere. Single-container (S tier)
# deployments never define `worker`/`gateway` at all, so this always
# prints nothing there — the one-shot recreate path below is unchanged.
list_api_replicas() {
    grep -qx worker <<<"$RESOLVED_SERVICES" || return 0
    grep -qx gateway <<<"$RESOLVED_SERVICES" || return 0
    grep -E '^api[0-9]+$' <<<"$RESOLVED_SERVICES" | sort || true
}

# wait_for_readyz: polls /readyz INSIDE the replica's own container — api
# replicas are proxy-only exposure under docker-compose.mtier.yml (no host
# port to curl from the VM directly), so this shells into the container via
# `docker compose exec`. /readyz (app/api/health_probes.py) answers 503
# until ready, 200 with {"status":"ready", ...} once it is — `curl -sf`
# already fails (empty stdout) on the 503 case, so the grep is a cheap
# double-check rather than the only signal. Both knobs are overridable env
# (the bash-harness unit test uses a near-zero interval/timeout instead of
# sleeping through the production defaults).
READYZ_POLL_INTERVAL="${AGNES_AUTO_UPGRADE_READYZ_INTERVAL:-5}"
READYZ_POLL_TIMEOUT="${AGNES_AUTO_UPGRADE_READYZ_TIMEOUT:-120}"
wait_for_readyz() {
    local svc="$1"
    local waited=0
    while :; do
        if docker compose exec -T "$svc" curl -sf -m 5 http://localhost:8000/readyz 2>/dev/null \
            | grep -q '"status"[[:space:]]*:[[:space:]]*"ready"'; then
            return 0
        fi
        [ "$waited" -ge "$READYZ_POLL_TIMEOUT" ] && return 1
        sleep "$READYZ_POLL_INTERVAL"
        waited=$((waited + READYZ_POLL_INTERVAL))
    done
}

# recreate_role_split: worker + gateway recreate together first (they sit
# behind no load balancer, so no readyz gate buys anything for them); the
# api replicas passed as args then recreate ONE AT A TIME, each gated on
# its own /readyz before the next is even touched. A replica that never
# reports ready within the bounded timeout ABORTS the whole rollout —
# alerts and returns non-zero WITHOUT recreating the remaining replicas,
# which stay on the previous image and keep serving traffic. The initial
# worker+gateway recreate gets the same abort posture: a hard failure
# there (bad image, compose config error, daemon hiccup) must not fall
# through into recreating api replicas against a worker/gateway pair that
# never came up — alert and abort before touching any api replica.
recreate_role_split() {
    if ! docker compose ${PROFILE_ARGS[@]+"${PROFILE_ARGS[@]}"} up -d --no-deps worker gateway; then
        send_rollout_alert "agnes-auto-upgrade: ABORTED role-split rolling recreate — worker/gateway recreate failed (docker compose up -d --no-deps worker gateway exited non-zero). Api replicas were not touched and remain on the previous image."
        return 1
    fi

    local svc
    for svc in "$@"; do
        if ! docker compose ${PROFILE_ARGS[@]+"${PROFILE_ARGS[@]}"} up -d --no-deps "$svc"; then
            send_rollout_alert "agnes-auto-upgrade: ABORTED role-split rolling recreate — docker compose up -d --no-deps $svc exited non-zero. Remaining api replicas left on the previous image."
            return 1
        fi
        if ! wait_for_readyz "$svc"; then
            send_rollout_alert "agnes-auto-upgrade: ABORTED role-split rolling recreate — $svc did not report /readyz ready within ${READYZ_POLL_TIMEOUT}s. Remaining api replicas left on the previous image."
            return 1
        fi
        logger -t agnes-auto-upgrade "rolling recreate: $svc ready, proceeding"
    done
    converge_proxy_alone || return 1
}

proxy_up_and_serving() {
    docker compose ${PROFILE_ARGS[@]+"${PROFILE_ARGS[@]}"} up -d --no-deps "$1" </dev/null || return 1
    local waited=0
    while :; do
        docker compose ${PROFILE_ARGS[@]+"${PROFILE_ARGS[@]}"} exec -T "$1" wget -qO /dev/null -T 3 http://127.0.0.1:2019/config/ </dev/null 2>/dev/null && return 0
        [ "$waited" -ge "$PROXY_READY_TIMEOUT" ] && return 1
        sleep 1
        waited=$((waited + 1))
    done
}

PROXY_READY_TIMEOUT="${AGNES_AUTO_UPGRADE_PROXY_TIMEOUT:-20}"
case "$PROXY_READY_TIMEOUT" in
    ''|*[!0-9]*|?????*) PROXY_READY_TIMEOUT=20 ;;
esac
converge_proxy_alone() {
    local proxy
    while IFS= read -r proxy; do
        proxy_up_and_serving "$proxy" && continue
        proxy_up_and_serving "$proxy" && continue
        send_rollout_alert "agnes-auto-upgrade: ABORTED role-split rollout — $proxy did not come back serving its configuration after two attempts once the api replicas were rolled; the remaining services were not converged."
        return 1
    done < <(grep -xE 'caddy|caddy-mtier' <<<"$RESOLVED_SERVICES" || true)
}

# sync_or_refresh_busy: populates the DEFER_REASON array (global) and
# returns true (0) when either signal says "busy" — the original
# /api/sync/status lock, OR (new) a queued/claimed `data-refresh` job
# actually running in the worker (GET /api/jobs, same require_admin gate
# every other admin endpoint uses, accepting the SCHEDULER_API_TOKEN
# bearer per app/api/jobs.py). Needed because sync now runs in the worker
# process under role-split — /api/sync/status alone only reflects this
# process's in-memory lock and under-reports when the worker is a separate
# container. Fails OPEN on an unreachable app or a missing token, exactly
# like the original probe: being stuck on a wedged previous version is
# worse than interrupting a hypothetical sync.
premigrate_new_image() {
    [ -n "$(docker compose ${PROFILE_ARGS[@]+"${PROFILE_ARGS[@]}"} ps -q 2>/dev/null | head -1)" ] || return 0
    grep -qx migrate <<<"$RESOLVED_SERVICES" || return 0
    if [ "$(cat "$PREMIGRATE_FAILED_MARKER" 2>/dev/null || true)" = "$TAG_ID" ]; then
        echo "$(date): pre-migration of $IMAGE ($TAG_ID) failed on an earlier tick - holding the running stack until a new image arrives"
        return 1
    fi
    if grep -qx postgres <<<"$RESOLVED_SERVICES"; then
        docker compose ${PROFILE_ARGS[@]+"${PROFILE_ARGS[@]}"} up -d --no-recreate --wait postgres >/dev/null 2>&1 || true
    fi
    if (umask 077 && docker compose ${PROFILE_ARGS[@]+"${PROFILE_ARGS[@]}"} run --rm --no-deps -T migrate >"$PREMIGRATE_LOG" 2>&1); then
        rm -f "$PREMIGRATE_FAILED_MARKER" "$PREMIGRATE_LOG"
        return 0
    fi
    printf '%s\n' "$TAG_ID" > "$PREMIGRATE_FAILED_MARKER"
    echo "$(date): pre-migration of $IMAGE ($TAG_ID) failed - containers not recreated; output in $PREMIGRATE_LOG"
    send_rollout_alert "agnes-auto-upgrade: pre-migration of $IMAGE failed - containers NOT recreated, the stack keeps serving the previous image. Migration output: $PREMIGRATE_LOG on the VM."
    return 1
}

sync_or_refresh_busy() {
    DEFER_REASON=()
    local lock_json jobs_json
    lock_json=$(curl -sf --max-time 5 http://localhost:8000/api/sync/status 2>/dev/null || true)
    if echo "$lock_json" | grep -q '"locked"[[:space:]]*:[[:space:]]*true'; then
        DEFER_REASON+=("sync/status locked")
    fi
    if [ -n "$SCHEDULER_API_TOKEN" ]; then
        jobs_json=$(curl -sf --max-time 5 \
            -H "Authorization: Bearer $SCHEDULER_API_TOKEN" \
            "http://localhost:8000/api/jobs?kind=data-refresh&status=running&limit=1" 2>/dev/null || true)
        if echo "$jobs_json" | grep -q '"id"'; then
            DEFER_REASON+=("data-refresh job running")
        fi
    fi
    [ "${#DEFER_REASON[@]}" -gt 0 ]
}

# Drift-based change detection — STATELESS on the image side, marker-based
# on the config side. The previous implementation compared the local tag
# digest before/after the pull; that permanently LOST a deferred upgrade:
# the deferring tick's pull had already moved the local tag, so the next
# tick saw before == after, concluded "no change", and never recreated —
# the container stayed on the old image until the *next* release shipped
# (observed live: a VM ran a stale image for 8+ hours with the new tag
# sitting pulled beside it). Comparing what is actually RUNNING against
# what the tag points to has no such window: drift persists across ticks
# until a recreate succeeds.
# Role-split topology check runs here (not earlier) so it sees the fully
# resolved COMPOSE_FILE/COMPOSE_PROFILES (including any tls/gcplogs overlay
# appended above) — `docker compose config --services` needs the same
# environment `up`/`ps` below will use. Single-container deployments never
# define `worker`/`gateway`, so API_REPLICAS is always empty there and the
# one-shot recreate path is exercised unchanged.
if ! RESOLVED_SERVICES=$(docker compose ${PROFILE_ARGS[@]+"${PROFILE_ARGS[@]}"} config --services 2>/dev/null) \
    && ! RESOLVED_SERVICES=$(docker compose ${PROFILE_ARGS[@]+"${PROFILE_ARGS[@]}"} config --services 2>/dev/null); then
    logger -t agnes-auto-upgrade "WARN: docker compose config --services failed twice; skipping this tick so the topology is not guessed"
    exit 0
fi
API_REPLICAS=()
while IFS= read -r _api_svc; do
    [ -n "$_api_svc" ] && API_REPLICAS+=("$_api_svc")
done < <(list_api_replicas || true)

if [ "${#API_REPLICAS[@]}" -ge 1 ]; then
    ROLE_SPLIT=1
    # All role services extend the same base `app` image, so any one of
    # them is a valid drift reference; `worker` is never gated behind the
    # tls/gcplogs profile logic above, unlike `app` itself under mtier
    # (profiles: ["standalone"], never started there).
    DRIFT_REF_SERVICES=(worker gateway "${API_REPLICAS[@]}")
else
    ROLE_SPLIT=0
    DRIFT_REF_SERVICES=(app)
    _services=$RESOLVED_SERVICES
    if ! grep -qx app <<<"$_services" && grep -qx worker <<<"$_services"; then
        DRIFT_REF_SERVICES=()
        while IFS= read -r _ref_svc; do
            [ -n "$_ref_svc" ] && DRIFT_REF_SERVICES+=("$_ref_svc")
        done < <(grep -xE 'api|gateway|worker|worker-[a-z0-9-]+' <<<"$_services" || true)
    fi
fi

TAG_ID=$(docker images --no-trunc --format '{{.ID}}' "$IMAGE" | head -1)
# No local tag image (pull failed on a fresh host) → nothing to compare,
# skip. No running reference container → recreate (compose up starts it).
IMAGE_DRIFT=0
if [ -n "$TAG_ID" ]; then
    for _ref_svc in "${DRIFT_REF_SERVICES[@]}"; do
        RUNNING_CID=$(docker compose ps -q "$_ref_svc" 2>/dev/null | head -1)
        RUNNING_ID=""
        if [ -n "$RUNNING_CID" ]; then
            RUNNING_ID=$(docker inspect --format '{{.Image}}' "$RUNNING_CID" 2>/dev/null || true)
        fi
        if [ "$RUNNING_ID" != "$TAG_ID" ]; then
            IMAGE_DRIFT=1
            break
        fi
    done
fi

# Config drift had the same lost-defer hole — the re-fetch above already
# rewrote the files before the defer exits, so a before/after comparison
# forgets the change by the next tick. Track the hash that was in effect
# at the last successful recreate in a marker file; drift = current hash
# != marker. Lazily initialized so the first tick after this script lands
# on a VM records the status quo instead of forcing a spurious recreate.
CONFIG_MARKER=/opt/agnes/.agnes-config-applied
# First-deferred-tick timestamp for the drift now pending (see the defer
# guard below). Absent = nothing has been deferred since the last recreate.
DEFER_MARKER=/opt/agnes/.agnes-upgrade-deferred-since
ROLLOUT_MARKER=/opt/agnes/.agnes-rollout-pending
PREMIGRATE_FAILED_MARKER=/opt/agnes/.agnes-premigrate-failed
PREMIGRATE_LOG=/opt/agnes/.agnes-premigrate-failed.log
if [ ! -f "$CONFIG_MARKER" ]; then
    printf '%s\n' "$CONFIG_AFTER" > "$CONFIG_MARKER"
fi
CONFIG_APPLIED=$(cat "$CONFIG_MARKER" 2>/dev/null || true)
CONFIG_DRIFT=0
if [ "$CONFIG_AFTER" != "$CONFIG_APPLIED" ]; then
    CONFIG_DRIFT=1
else
    publish_config_hash
fi

ROLLOUT_PENDING=0
[ -f "$ROLLOUT_MARKER" ] && ROLLOUT_PENDING=1

if [ "$IMAGE_DRIFT" = "1" ] || [ "$CONFIG_DRIFT" = "1" ] || [ "$ROLLOUT_PENDING" = "1" ]; then
    REASON=()
    [ "$IMAGE_DRIFT" = "1" ] && REASON+=("image drift")
    [ "$CONFIG_DRIFT" = "1" ] && REASON+=("config files")
    [ "$ROLLOUT_PENDING" = "1" ] && REASON+=("unfinished rollout")

    # Sync-in-flight defer guard. ``docker compose up -d`` recreates the
    # uvicorn worker, which kills any in-flight extractor / materialized
    # pass that was holding ``_sync_lock`` — so we delay the upgrade until
    # the current sync finishes (typically minutes for small tables,
    # longer for big Snowflake UNLOADs). Deferring is SAFE with the drift
    # detection above: the drift persists until a recreate actually
    # succeeds, so the next 5-min tick re-detects the same pending change
    # — there is no state to lose. Both probes fail OPEN (see
    # sync_or_refresh_busy above): an unreachable app, an older release
    # without one of the endpoints, or a missing SCHEDULER_API_TOKEN
    # proceed with the upgrade rather than wedge on the previous version.
    #
    # AGNES_UPGRADE_MAX_DEFER_SECONDS bounds that wait (see the read near
    # the top). The clock starts at the FIRST deferred tick for the current
    # pending drift — recorded in DEFER_MARKER, cleared on every successful
    # recreate — so the cap measures how long this specific upgrade has been
    # held back, not how long the box has been up.
    if sync_or_refresh_busy; then
        if [ "$UPGRADE_MAX_DEFER_SECONDS" = "0" ]; then
            echo "$(date): sync/refresh in flight (${DEFER_REASON[*]}) but AGNES_UPGRADE_MAX_DEFER_SECONDS=0 — recreating anyway"
            logger -t agnes-auto-upgrade "defer disabled (AGNES_UPGRADE_MAX_DEFER_SECONDS=0): recreating despite ${DEFER_REASON[*]}"
        else
            NOW_EPOCH=$(date +%s)
            DEFER_SINCE=$(cat "$DEFER_MARKER" 2>/dev/null || true)
            case "$DEFER_SINCE" in
                ""|*[!0-9]*) DEFER_SINCE="$NOW_EPOCH"; printf '%s\n' "$NOW_EPOCH" > "$DEFER_MARKER" ;;
            esac
            DEFER_WAITED=$((NOW_EPOCH - DEFER_SINCE))
            if [ -n "$UPGRADE_MAX_DEFER_SECONDS" ] && [ "$DEFER_WAITED" -ge "$UPGRADE_MAX_DEFER_SECONDS" ]; then
                echo "$(date): sync/refresh in flight (${DEFER_REASON[*]}) but pending ${REASON[*]} has waited ${DEFER_WAITED}s (cap ${UPGRADE_MAX_DEFER_SECONDS}s) — recreating anyway"
                logger -t agnes-auto-upgrade "defer cap reached after ${DEFER_WAITED}s: recreating despite ${DEFER_REASON[*]}"
            else
                echo "$(date): sync/refresh in flight (${DEFER_REASON[*]}; pending: ${REASON[*]}) — deferring recreate to next tick"
                logger -t agnes-auto-upgrade "deferred recreate: sync/refresh in flight (${DEFER_REASON[*]})"
                exit 0
            fi
        fi
    fi

    if [ "$CHAT_PROVIDER" = "docker" ]; then
        if [ ! -x /opt/agnes/scripts/ops/agnes-chat-sandbox-image.sh ] || ! /opt/agnes/scripts/ops/agnes-chat-sandbox-image.sh "$IMAGE"; then
            send_rollout_alert "agnes-auto-upgrade: sandbox preparation failed; serving containers were not replaced"
            exit 1
        fi
        if ! prepare_native_sidecar; then
            exit 1
        fi
    fi

    if [ "$IMAGE_DRIFT" = "1" ] && ! premigrate_new_image; then
        exit 1
    fi

    echo "$(date): change detected (${REASON[*]}) — recreating containers"

    # Re-align ownership of mounted state to the image's runtime user
    # before bringing containers up. Catches root → non-root UID
    # transitions across upgrades — old root-owned files would otherwise
    # cause PermissionError on .session_secret / DuckDB on the new
    # image's first start. Idempotent (no-op when ownership already
    # matches). The Dockerfile pins runtime to uid:gid 999:999 today
    # (`useradd --system --uid 999 ... agnes`); read it back from the
    # image config to stay honest if that ever changes. Only relevant
    # when the image actually changed.
    if [ "$IMAGE_DRIFT" = "1" ]; then
        IMAGE_USER=$(docker image inspect -f '{{.Config.User}}' "$IMAGE" 2>/dev/null || true)
        if [ -n "$IMAGE_USER" ] && [ "$IMAGE_USER" != "root" ] && [ "$IMAGE_USER" != "0" ]; then
            # IMAGE_USER may be "agnes" (name) or "999" or "999:999".
            # Resolve via /etc/passwd inside the image — works without
            # requiring a shell in the runtime layer.
            IMAGE_UIDGID=$(docker run --rm --entrypoint cat "$IMAGE" /etc/passwd 2>/dev/null \
                | awk -F: -v u="${IMAGE_USER%%:*}" '$1==u || $3==u {print $3":"$4; exit}')
            if [ -n "$IMAGE_UIDGID" ]; then
                # /data/tmp is the default ``AGNES_TEMP_DIR`` from
                # docker-compose.yml — Snowflake-UNLOAD slice staging
                # and CSV intermediates land here. Without an explicit
                # mkdir + chown, the runtime user can't create it
                # under a root-owned ``/data`` (the data disk's root
                # comes up root-owned on first mount). ``mkdir -p``
                # is idempotent so existing dirs survive.
                mkdir -p /data/tmp 2>/dev/null || true
                for d in "$STATE_DIR" /data/extracts /data/analytics /data/tmp; do
                    [ -d "$d" ] && chown -R "$IMAGE_UIDGID" "$d" 2>/dev/null || true
                done
            fi
        fi
    fi
    # ${arr[@]+"${arr[@]}"} pattern: expands to nothing when array is
    # empty (vs. plain "${arr[@]}" which trips `set -u` on bash <4.4).
    # COMPOSE_FILE (incl. any conditionally-appended overlays) is exported
    # above and picked up by docker compose automatically.
    #
    # Role-split topology: sequential /readyz-gated rolling recreate
    # (worker+gateway, then api replicas one at a time) instead of the
    # one-shot recreate — see recreate_role_split above. A persistent
    # readyz failure aborts here WITHOUT touching the config marker below,
    # so the next tick re-detects the same pending drift and retries; the
    # remaining api replicas are left serving the previous image.
    if [ "$ROLE_SPLIT" = "1" ]; then
        : > "$ROLLOUT_MARKER"
        if ! recreate_role_split "${API_REPLICAS[@]}"; then
            echo "$(date): role-split rolling recreate ABORTED (${REASON[*]}) — see logs/alert" >&2
            exit 1
        fi
    fi
    if [[ ":$COMPOSE_FILE:" == *":docker-compose.kai-agent.yml:"* ]]; then
        # The optional kai-agent engine overlay (startup-script section 4c)
        # must not gate the app's recreate: the engine's one-shot migrate is
        # a hard start condition for the ENGINE service, and under `set -e`
        # a broken engine image or failed migration would abort this tick
        # right here — config marker never written, self-update below never
        # runs. Mirror the startup script's split: base stack strictly with
        # the overlay filtered out, then the full list tolerantly.
        _kai_full_compose_file="$COMPOSE_FILE"
        COMPOSE_FILE=$(printf '%s' "$COMPOSE_FILE" | tr ':' '\n' \
            | grep -vx 'docker-compose.kai-agent.yml' | paste -sd: -)
        export COMPOSE_FILE
        docker compose ${PROFILE_ARGS[@]+"${PROFILE_ARGS[@]}"} up -d ${SCALE_ARGS[@]+"${SCALE_ARGS[@]}"}
        COMPOSE_FILE="$_kai_full_compose_file"
        export COMPOSE_FILE
        docker compose ${PROFILE_ARGS[@]+"${PROFILE_ARGS[@]}"} up -d ${SCALE_ARGS[@]+"${SCALE_ARGS[@]}"} \
            || logger -t agnes-auto-upgrade "WARN: kai-agent engine sidecar failed to start; base stack recreated — next tick retries"
    else
        docker compose ${PROFILE_ARGS[@]+"${PROFILE_ARGS[@]}"} up -d ${SCALE_ARGS[@]+"${SCALE_ARGS[@]}"}
    fi
    # Record the config hash that is now in effect — config drift is
    # declared against this marker on subsequent ticks.
    printf '%s\n' "$CONFIG_AFTER" > "$CONFIG_MARKER"
    rm -f "$ROLLOUT_MARKER"
    publish_config_hash
    # This drift is applied — the next deferral starts its own clock.
    rm -f "$DEFER_MARKER"
    # (The image this recreate just superseded is collected by the GC at the
    # top of the next tick — 5 minutes, versus never on a box that stops
    # drifting. See the prune block above the pull.)
else
    # No pending drift on this tick, so any deferral clock belongs to a drift
    # that is gone — a stable tag rolled back onto the running image, or a
    # config file reverted to the applied hash. DEFER_MARKER timestamps the
    # first deferred tick FOR ONE pending drift; left behind, the NEXT,
    # unrelated drift would inherit this one's start time and could blow
    # through the cap on its very first tick, interrupting a sync it should
    # have deferred. Clearing it here is the only other way out besides a
    # successful recreate.
    rm -f "$DEFER_MARKER"
fi

CADDY_CID=$(docker compose ${PROFILE_ARGS[@]+"${PROFILE_ARGS[@]}"} ps -q caddy 2>/dev/null | head -n1 || true)
if [ -n "$CADDY_CID" ] && [ -s "$APP_DIR/Caddyfile" ]; then
    CADDY_SEEN=$(docker exec "$CADDY_CID" cat /etc/caddy/Caddyfile 2>/dev/null) || CADDY_SEEN=""
    if [ -n "$CADDY_SEEN" ] && [ "$CADDY_SEEN" != "$(cat "$APP_DIR/Caddyfile")" ]; then
        echo "$(date): caddy serves a Caddyfile that differs from $APP_DIR/Caddyfile — recreating caddy"
        if docker compose ${PROFILE_ARGS[@]+"${PROFILE_ARGS[@]}"} up -d --no-deps --force-recreate caddy; then
            logger -t agnes-auto-upgrade "recreated caddy to load the current Caddyfile"
        else
            logger -t agnes-auto-upgrade "WARN: recreating caddy to load the current Caddyfile failed — next tick retries"
        fi
    fi
fi

