#!/bin/bash
set -euo pipefail

APP_DIR="${AGNES_APP_DIR:-/opt/agnes}"
ENV_FILE="$APP_DIR/.env"
STATE_DIR="${STATE_DIR:-/data/state}"
INCUS_DIR=/var/lib/incus
POOL_GIB=24
ZABBLY_KEY=/etc/apt/keyrings/zabbly.asc
ZABBLY_FINGERPRINT=4EFC590696CB15B87C73A3AD82CC8797C838DCFD
ZABBLY_SOURCES=/etc/apt/sources.list.d/zabbly-incus-lts-6.0.sources
SIDECAR=agnes-computers-runner-1
IMAGE_DIR=/var/lib/agnes-computers/image
IMAGE_LOG=/var/log/agnes-computer-image.log
IMAGE_LOCK=/run/agnes-computer-image.lock
IMAGE_RETRY_SECONDS=21600

log() {
  echo "agnes-computers-host: $*" >&2
}

computers_config() {
  python3 - "$APP_DIR/config/instance.yaml" "$STATE_DIR/instance.yaml" <<'PY'
import sys

import yaml


def load(path, layer):
    try:
        with open(path, encoding="utf-8") as handle:
            data = yaml.safe_load(handle) or {}
    except OSError:
        return {}
    except yaml.YAMLError as exc:
        print(f"agnes-computers-host: the {layer} instance.yaml at {path} is not valid YAML: {exc}", file=sys.stderr)
        if layer == "overlay":
            print("off auto")
            sys.exit(0)
        return {}
    return data if isinstance(data, dict) else {}


def merge(base, patch):
    out = dict(base)
    for key, value in patch.items():
        out[key] = merge(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else value
    return out


data = merge(load(sys.argv[1], "static"), load(sys.argv[2], "overlay"))
features = data.get("features") if isinstance(data.get("features"), dict) else {}
computers = data.get("computers") if isinstance(data.get("computers"), dict) else {}
enabled = "on" if features.get("computers_enabled") is True else "off"
image = "pinned" if computers.get("image") else str(computers.get("kind") or "auto")
print(enabled, image)
PY
}

computers_enabled() {
  [ "$(computers_config | cut -d' ' -f1)" = on ]
}

image_wanted() {
  computers_config | cut -d' ' -f2
}

put() {
  local path=$1 content=$2
  if [ -f "$path" ] && [ "$(cat "$path")" = "$content" ]; then
    return 1
  fi
  mkdir -p "$(dirname "$path")"
  printf '%s\n' "$content" > "$path"
}

running_incus() {
  if incus info >/dev/null 2>&1; then
    return 1
  fi
  systemctl start incus.socket incus.service
  local attempt
  for attempt in $(seq 1 30); do
    incus info >/dev/null 2>&1 && return 0
    sleep "$attempt"
  done
  log "Incus does not answer"
  exit 1
}

install_incus() {
  if command -v incus >/dev/null 2>&1; then
    return 1
  fi
  . /etc/os-release
  if [ "${ID:-}" != ubuntu ]; then
    log "installing Incus needs Ubuntu, found ${ID:-unknown}"
    exit 1
  fi
  install -m 0755 -d "$(dirname "$ZABBLY_KEY")"
  curl -fsSL https://pkgs.zabbly.com/key.asc -o "$ZABBLY_KEY.new"
  local found
  found="$(gpg --show-keys --with-colons "$ZABBLY_KEY.new" 2>/dev/null | awk -F: '/^fpr:/{print $10; exit}')"
  if [ "$found" != "$ZABBLY_FINGERPRINT" ]; then
    rm -f "$ZABBLY_KEY.new"
    log "the Zabbly key has fingerprint ${found:-none}, expected $ZABBLY_FINGERPRINT"
    exit 1
  fi
  mv "$ZABBLY_KEY.new" "$ZABBLY_KEY"
  put "$ZABBLY_SOURCES" "Enabled: yes
Types: deb
URIs: https://pkgs.zabbly.com/incus/lts-6.0
Suites: $VERSION_CODENAME
Components: main
Architectures: $(dpkg --print-architecture)
Signed-By: $ZABBLY_KEY" || true
  DEBIAN_FRONTEND=noninteractive apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq incus btrfs-progs >/dev/null
  systemctl enable --now incus.socket incus.service >/dev/null 2>&1
  local attempt
  for attempt in $(seq 1 30); do
    incus version >/dev/null 2>&1 && return 0
    sleep "$attempt"
  done
  log "Incus did not answer after the install"
  exit 1
}

preseed() {
  if ! incus storage show agnes >/dev/null 2>&1; then
    local free_gib
    free_gib="$(df -BG --output=avail "$INCUS_DIR" | tail -1 | tr -dc '0-9')"
    if [ "${free_gib:-0}" -le "$POOL_GIB" ]; then
      log "only ${free_gib:-0} GiB free on the boot disk under $INCUS_DIR; the $POOL_GIB GiB pool needs more, so give the host a larger boot disk"
      exit 1
    fi
    incus storage create agnes btrfs "size=${POOL_GIB}GiB"
  fi
  if ! incus network show incusbr0 >/dev/null 2>&1; then
    incus network create incusbr0 ipv4.address=10.77.0.1/24 ipv4.nat=true ipv6.address=none
  fi
  local devices
  devices="$(incus profile device list default)"
  if ! printf '%s\n' "$devices" | grep -qx root; then
    incus profile device add default root disk path=/ pool=agnes
  fi
  if ! printf '%s\n' "$devices" | grep -qx eth0; then
    incus profile device add default eth0 nic network=incusbr0 name=eth0
  fi
}

egress() {
  local changed=1
  put /usr/local/sbin/agnes-incus-forward '#!/bin/sh
set -e
uplink="$(ip -o route show default | awk '"'"'{print $5; exit}'"'"')"
[ -n "$uplink" ]
while iptables -D DOCKER-USER -i incusbr0 -j ACCEPT 2>/dev/null; do :; done
iptables -C DOCKER-USER -i incusbr0 -o "$uplink" -j ACCEPT 2>/dev/null || iptables -I DOCKER-USER -i incusbr0 -o "$uplink" -j ACCEPT
iptables -C DOCKER-USER -o incusbr0 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT 2>/dev/null || iptables -I DOCKER-USER -o incusbr0 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
while iptables -D DOCKER-USER -i incusbr0 -d 169.254.169.254 -j REJECT 2>/dev/null; do :; done
iptables -I DOCKER-USER -i incusbr0 -d 169.254.169.254 -j REJECT' && changed=0
  chmod 0755 /usr/local/sbin/agnes-incus-forward
  put /etc/systemd/system/agnes-incus-forward.service "[Unit]
Description=Let Incus instances reach the network past Docker's FORWARD policy, egress only, never the cloud metadata server
After=docker.service
Requires=docker.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/sbin/agnes-incus-forward

[Install]
WantedBy=multi-user.target" && changed=0
  if [ "$changed" = 0 ]; then
    systemctl daemon-reload
    systemctl enable agnes-incus-forward.service >/dev/null 2>&1
  fi
  /usr/local/sbin/agnes-incus-forward
}

data_nosuid() {
  local target options wanted=1 tmp
  target="$(findmnt -no TARGET -T "$STATE_DIR" 2>/dev/null || true)"
  if [ -z "$target" ] || [ "$target" = / ]; then
    log "the data directory is not a mount of its own, so it is not made nosuid; mount it nosuid,nodev by hand"
    return 0
  fi
  options="$(findmnt -no OPTIONS "$target")"
  case ",$options," in *,nosuid,*) ;; *) wanted=0 ;; esac
  case ",$options," in *,nodev,*) ;; *) wanted=0 ;; esac
  if [ "$wanted" = 0 ]; then
    mount -o remount,nosuid,nodev "$target"
  fi
  tmp="$(mktemp)"
  awk -v t="$target" '$1 !~ /^#/ && $2 == t {
    if ($4 !~ /(^|,)nosuid(,|$)/) $4 = $4 ",nosuid"
    if ($4 !~ /(^|,)nodev(,|$)/) $4 = $4 ",nodev"
  } { print }' /etc/fstab > "$tmp"
  if ! cmp -s "$tmp" /etc/fstab; then
    cat "$tmp" > /etc/fstab
  fi
  rm -f "$tmp"
}

env_lines() {
  local gid profiles wanted tmp
  gid="$(getent group incus-admin | cut -d: -f3)"
  if [ -z "$gid" ]; then
    log "the incus-admin group is missing"
    exit 1
  fi
  profiles="$(sed -n 's/^COMPOSE_PROFILES=//p' "$ENV_FILE" | tail -n 1)"
  case ",$profiles," in
    *,computers,*) wanted="$profiles" ;;
    *) wanted="${profiles:+$profiles,}computers" ;;
  esac
  if grep -qxF "INCUS_GID=$gid" "$ENV_FILE" && grep -qxF "COMPOSE_PROFILES=$wanted" "$ENV_FILE"; then
    return 1
  fi
  tmp="$(mktemp)"
  grep -v -E '^(INCUS_GID|COMPOSE_PROFILES)=' "$ENV_FILE" > "$tmp" || true
  printf 'INCUS_GID=%s\nCOMPOSE_PROFILES=%s\n' "$gid" "$wanted" >> "$tmp"
  cat "$tmp" > "$ENV_FILE"
  rm -f "$tmp"
}

sidecar() {
  local restart=$1
  if [ -z "$(docker ps -q --filter "name=^${SIDECAR}\$" --filter status=running)" ] || [ "$restart" = 0 ]; then
    (cd "$APP_DIR" && docker compose --profile computers up -d --no-deps --force-recreate computers-runner)
  fi
}

image_current() {
  local flavour=$1 release=$2 sha=$3 name kind
  while read -r name; do
    case "$name" in agnes-computer/*) ;; *) continue ;; esac
    case "$name" in */container) kind=container ;; *) kind=vm ;; esac
    [ "$kind" = "$flavour" ] || continue
    name="${name#agnes-computer/}"
    name="${name%/container}"
    [ "${name%%[+_]*}" = "$release" ] || continue
    [ "$(cat "$IMAGE_DIR/sha-$name-$flavour" 2>/dev/null)" = "$sha" ] && return 0
  done < <(incus image alias list --format csv | cut -d, -f1)
  return 1
}

image() {
  local wanted flavour version tag alias release
  wanted="$(image_wanted)"
  if [ "$wanted" = pinned ]; then
    return 0
  fi
  case "$wanted" in
    container) flavour=container ;;
    vm) flavour=vm ;;
    *) if [ -e /dev/kvm ]; then flavour=vm; else flavour=container; fi ;;
  esac
  version="$(docker exec "$SIDECAR" python -c 'from app.version import APP_VERSION; print(APP_VERSION)' 2>/dev/null || true)"
  if [ -z "$version" ] || [ "$version" = "0.0.0+dev" ]; then
    log "cannot read the running version from $SIDECAR; the computer image is not checked this tick"
    return 0
  fi
  tag="${version//+/_}"
  release="${tag%%_*}"
  alias="agnes-computer/$tag"
  if [ "$flavour" = container ]; then
    alias="$alias/container"
  fi
  mkdir -p "$IMAGE_DIR"
  local work="$IMAGE_DIR/build" sha
  exec 9>"$IMAGE_LOCK"
  if ! flock -n 9; then
    exec 9>&-
    return 0
  fi
  rm -rf "$work"
  mkdir -p "$work/scripts/dev/lab" "$work/app/computer"
  if ! docker cp "$SIDECAR:/app/scripts/dev/lab/build-image.sh" "$work/scripts/dev/lab/build-image.sh" >/dev/null \
    || ! docker cp "$SIDECAR:/app/app/computer/cloud-init.yaml" "$work/app/computer/cloud-init.yaml" >/dev/null; then
    log "cannot copy the image build files from $SIDECAR"
    exec 9>&-
    return 0
  fi
  sha="$(sha256sum "$work/app/computer/cloud-init.yaml" | cut -d' ' -f1)"
  local failed="$IMAGE_DIR/failed-$tag-$flavour"
  if image_current "$flavour" "$release" "$sha" \
    || { [ -f "$failed" ] && [ "$(cat "$failed")" = "$sha" ] \
      && [ $(( $(date +%s) - $(stat -c %Y "$failed") )) -lt "$IMAGE_RETRY_SECONDS" ]; }; then
    exec 9>&-
    return 0
  fi
  chmod 0755 "$work/scripts/dev/lab/build-image.sh"
  local args=("--version=$version" "--cloud-init=$work/app/computer/cloud-init.yaml")
  if [ "$flavour" = container ]; then
    args+=(--container)
  fi
  log "building the computer image $alias in the background; progress in $IMAGE_LOG"
  setsid bash -c '
    alias=$1 flavour=$2 sha=$3 record=$4 failed=$5 log=$6 build=$7; shift 7
    {
      echo "$(date -u +%FT%TZ) building $alias"
      clean=(--clean)
      if [ "$flavour" = container ]; then clean+=(--container); fi
      timeout 900 "$build" "${clean[@]}" || true
      if "$@"; then
        rm -f "$failed"
        printf "%s\n" "$sha" > "$record"
        incus image alias list --format csv | cut -d, -f1 | while read -r old; do
          case "$old" in "$alias") continue ;; agnes-computer/*) ;; *) continue ;; esac
          case "$old" in */container) kind=container ;; *) kind=vm ;; esac
          if [ "$kind" = "$flavour" ]; then
            incus image delete "$old" && echo "$(date -u +%FT%TZ) deleted the older image $old"
          fi
        done
        echo "$(date -u +%FT%TZ) published $alias"
      else
        timeout 900 "$build" "${clean[@]}" || true
        printf "%s\n" "$sha" > "$failed"
        echo "$(date -u +%FT%TZ) building $alias failed; the same build is tried again in six hours"
      fi
    } >>"$log" 2>&1
  ' agnes-computer-image "$alias" "$flavour" "$sha" "$IMAGE_DIR/sha-$tag-$flavour" "$failed" "$IMAGE_LOG" \
    "$work/scripts/dev/lab/build-image.sh" \
    timeout 10800 "$work/scripts/dev/lab/build-image.sh" "${args[@]}" </dev/null >/dev/null 2>&1 &
  exec 9>&-
}

main() {
  if [ ! -f "$ENV_FILE" ] || ! computers_enabled; then
    return 0
  fi
  local restart=1
  install_incus && restart=0
  running_incus && restart=0
  preseed
  egress
  data_nosuid
  env_lines && restart=0
  sidecar "$restart"
  image
}

main "$@"
