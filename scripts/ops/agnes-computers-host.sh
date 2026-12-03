#!/bin/bash
set -Eeuo pipefail
trap 'echo "agnes-computers-host: stopped at line $LINENO" >&2' ERR
export PATH="$PATH:/usr/local/sbin:/usr/sbin:/sbin"

APP_DIR="${AGNES_APP_DIR:-/opt/agnes}"
ENV_FILE="$APP_DIR/.env"
STATE_DIR="${STATE_DIR:-/data/state}"
INCUS_DIR="${AGNES_INCUS_DIR:-/var/lib/incus}"
INCUS_TIMEOUT=120
INCUS_IMPORT_TIMEOUT=600
INCUS_MINIMUM=6.0.1
POOL_LOW_MIB=64
WAIT_SECONDS=5
POOL_WAIT_ATTEMPTS=18
NETWORK_WAIT_ATTEMPTS=30
DISK="${AGNES_COMPUTERS_DISK:-/dev/disk/by-id/google-agnes-computers}"
DISK_EXPECTED="${AGNES_COMPUTERS_DISK_EXPECTED:-/etc/agnes-computers-disk}"
POOL_DIR="$INCUS_DIR/storage-pools/agnes"
NETWORK_DIR="$INCUS_DIR/networks/incusbr0"
NET_DIR=/sys/class/net
COMPUTERS_DIR="${AGNES_COMPUTERS_DIR:-/var/lib/agnes-computers}"
RECOVERY_MARKER="$COMPUTERS_DIR/recovery"
BOOT_ID_FILE="${AGNES_BOOT_ID_FILE:-/proc/sys/kernel/random/boot_id}"
POOL_GIB=24
ZABBLY_KEY=/etc/apt/keyrings/zabbly.asc
ZABBLY_FINGERPRINT=4EFC590696CB15B87C73A3AD82CC8797C838DCFD
ZABBLY_SOURCES=/etc/apt/sources.list.d/zabbly-incus-lts-6.0.sources
SIDECAR=agnes-computers-runner-1
IMAGE_DIR="$COMPUTERS_DIR/image"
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

run_incus() {
  timeout "$INCUS_TIMEOUT" incus "$@" </dev/null
}

INCUS_PY='
import json, subprocess, sys

sys.excepthook = lambda kind, value, _: print(f"agnes-computers-host: {kind.__name__}: {value}", file=sys.stderr)


def warn(text):
    print("agnes-computers-host: " + text, file=sys.stderr)


def stop(text):
    warn(text)
    sys.exit(1)


def query(path):
    try:
        done = subprocess.run(
            ["timeout", "120", "incus", "query", path], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, check=True
        )
        return json.loads(done.stdout)
    except (subprocess.CalledProcessError, ValueError):
        stop("Incus does not answer " + path)
'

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
  if run_incus info >/dev/null 2>&1; then
    return 1
  fi
  if [ "$MARKER_RESET" = no ]; then
    log "Incus does not answer, and $RECOVERY_MARKER forbids a fresh start; if this repeats, find the reason in journalctl -u incus and repair Incus by hand, then the next run goes on"
  fi
  systemctl start incus.socket incus.service
  local attempt
  for attempt in $(seq 1 30); do
    run_incus info >/dev/null 2>&1 && return 0
    sleep "$attempt"
  done
  log "Incus does not answer"
  exit 1
}

packages_installed() {
  type -P incus >/dev/null && dpkg-query -W -f '${Package} ${db:Status-Status} ${db:Status-Eflag}\n' 'incus*' btrfs-progs 2>/dev/null | awk '
    $2 == "installed" && $3 == "ok" { ok[$1] = 1; next }
    $2 != "not-installed" && $2 != "config-files" { broken = 1 }
    END { exit !(ok["incus"] && ok["btrfs-progs"] && !broken) }'
}

incus_from_zabbly() {
  case "$(dpkg-query -W -f '${Maintainer}' incus 2>/dev/null)" in *zabbly.com*) ;; *) return 1 ;; esac
}

install_incus() {
  local version broken
  if type -P incus >/dev/null \
    && { [ -z "$MARKER_PHASE" ] || { packages_installed && incus_from_zabbly; } || { [ "$MARKER_RESET" = no ] && ! incus_from_zabbly; }; }; then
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
  if [ -n "$MARKER_PHASE" ]; then
    DEBIAN_FRONTEND=noninteractive timeout 300 dpkg --configure -a </dev/null >&2 || true
  fi
  find /var/lib/apt/lists -type f ! -name lock -delete
  DEBIAN_FRONTEND=noninteractive apt-get update -qq
  version="$(apt-cache madison incus | awk '/pkgs\.zabbly\.com/ && !found { print $3; found = 1 }')"
  if [ -z "$version" ]; then
    log "the Zabbly repository offers no Incus, and no other Incus is installed instead"
    exit 1
  fi
  if [ -n "$MARKER_PHASE" ]; then
    broken="$(dpkg-query -W -f '${db:Status-Eflag} ${binary:Package}\n' | awk '$1 == "reinstreq" { print $2 }')"
    if [ -n "$broken" ]; then
      xargs env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-remove --reinstall <<<"$broken" >/dev/null || true
    fi
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --fix-broken --no-remove >/dev/null || true
  fi
  if ! DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-remove "incus=$version" btrfs-progs >/dev/null; then
    log "Incus cannot be installed"
    exit 1
  fi
  if ! packages_installed && ! { DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-remove --reinstall "incus=$version" btrfs-progs >/dev/null && packages_installed; }; then
    log "Incus is only partly installed and cannot be repaired"
    exit 1
  fi
  if ! incus_from_zabbly; then
    log "the installed Incus is not from the Zabbly repository"
    exit 1
  fi
  systemctl enable --now incus.socket incus.service >/dev/null 2>&1
  local attempt
  for attempt in $(seq 1 30); do
    run_incus version >/dev/null 2>&1 && return 0
    sleep "$attempt"
  done
  log "Incus did not answer after the install"
  exit 1
}

fail() {
  log "$*"
  exit 1
}

pool_info() {
  local info
  info="$(python3 -c "$INCUS_PY"'
for pool in query("/1.0/storage-pools?recursion=1"):
    if pool["name"] == "agnes":
        print(pool["status"], pool["config"].get("source", ""))
')"
  POOL_STATUS="${info%% *}"
  POOL_SOURCE="${info#* }"
}

read_blank() {
  python3 - "$DISK" <<'PY'
import os
import sys

MIB = 1024 * 1024
HEAD = 65 * MIB
THIRD_SUPERBLOCK = 256 * 1024 * MIB
SAMPLES = 1024
SAMPLE = 64 * 1024


def zeros(fd, offset, length):
    while length:
        data = os.pread(fd, min(length, MIB), offset)
        if not data:
            raise OSError("short read")
        if data.strip(b"\0"):
            return False
        offset += len(data)
        length -= len(data)
    return True


try:
    fd = os.open(sys.argv[1], os.O_RDONLY)
    size = os.lseek(fd, 0, os.SEEK_END)
    if size < HEAD + MIB:
        sys.exit(1)
    spans = [(0, HEAD), (size - MIB, MIB)]
    if size >= THIRD_SUPERBLOCK + SAMPLE:
        spans.append((THIRD_SUPERBLOCK, SAMPLE))
    spans += [((size - SAMPLE) * i // SAMPLES // SAMPLE * SAMPLE, SAMPLE) for i in range(SAMPLES)]
    blank = all(zeros(fd, offset, length) for offset, length in spans)
except OSError as exc:
    print(f"agnes-computers-host: {exc}", file=sys.stderr)
    sys.exit(2)
sys.exit(0 if blank else 1)
PY
}

pool_on_disk() {
  [ "$POOL_SOURCE" = "$DISK" ] || [ "$POOL_SOURCE" = "$(disk_uuid)" ]
}

classify_disk() {
  local probed rc=0 listing folder mount_point
  probed="$(blkid -p -o export "$DISK")" || rc=$?
  if [ "$rc" = 2 ] && [ -z "$probed" ]; then
    local differs=0
    read_blank || differs=$?
    case "$differs" in
      0) DISK_STATE=blank; return 0 ;;
      1) fail "the Computers disk $DISK is not blank but holds no filesystem blkid recognises; it is left untouched" ;;
      *) fail "the Computers disk $DISK cannot be read; it is left untouched" ;;
    esac
  fi
  if [ "$rc" != 0 ]; then
    fail "blkid cannot tell what is on the Computers disk $DISK (exit $rc); it is left untouched"
  fi
  if ! grep -qx TYPE=btrfs <<<"$probed" || ! grep -qx LABEL=agnes <<<"$probed" || grep -q '^PTTYPE=' <<<"$probed"; then
    fail "the Computers disk $DISK holds something other than the Incus pool agnes; it is left untouched"
  fi
  mount_point="$(mktemp -d)"
  rc=0
  listing="$(unshare --mount sh -c 'mount -o ro,rescue=nologreplay,nosuid,nodev,noexec,subvolid=5 "$1" "$2" && ls -1 "$2" && umount "$2"' sh "$DISK" "$mount_point")" || rc=$?
  rmdir "$mount_point"
  if [ "$rc" != 0 ]; then
    fail "the btrfs filesystem on the Computers disk $DISK cannot be mounted read-only; it is left untouched"
  fi
  for folder in containers custom images virtual-machines; do
    if ! grep -qx "$folder" <<<"$listing"; then
      fail "the btrfs filesystem on the Computers disk $DISK has no Incus folder $folder (another use of the disk, or a pool creation that was cut off); it is left untouched"
    fi
  done
  DISK_STATE=agnes
}

create_loop_pool() {
  local free_gib
  free_gib="$(df -BG --output=avail "$INCUS_DIR" | tail -1 | tr -dc '0-9')"
  if [ "${free_gib:-0}" -le "$POOL_GIB" ]; then
    log "only ${free_gib:-0} GiB free on the boot disk under $INCUS_DIR; the $POOL_GIB GiB pool needs more, so give the host a larger boot disk"
    exit 1
  fi
  run_incus storage create agnes btrfs "size=${POOL_GIB}GiB"
}

grow_pool() {
  local size used
  if [ "$POOL_STATUS" != Created ] || ! pool_on_disk; then
    return 0
  fi
  if ! size="$(blockdev --getsize64 "$DISK")" \
    || ! used="$(btrfs filesystem usage -b "$POOL_DIR" | awk '/Device size:/{print $3}')" \
    || [ -z "$used" ]; then
    log "cannot read the size of the pool agnes; it is not checked for growth this tick"
    return 0
  fi
  if [ "$size" -gt "$used" ] && ! btrfs filesystem resize max "$POOL_DIR" >&2; then
    log "the pool agnes keeps its $used bytes on a disk of $size"
  fi
}

disk_uuid() {
  blkid -p -s UUID -o value "$DISK"
}

pool_usable() {
  if [ "$POOL_STATUS" != Created ]; then
    return 1
  fi
  case "$POOL_SOURCE" in
    /*) [ -e "$POOL_SOURCE" ] ;;
    ????????-????-????-????-????????????) findfs "UUID=$POOL_SOURCE" >/dev/null 2>&1 ;;
  esac
}

await_pool() {
  local attempt
  for attempt in $(seq 1 "$POOL_WAIT_ATTEMPTS"); do
    if pool_usable; then
      return 0
    fi
    case "$POOL_STATUS" in
      Pending | Errored)
        hold_sidecar
        fail "the pool agnes is in state $POOL_STATUS, left by a creation that was cut off; check it and the Computers disk $DISK by hand"
        ;;
    esac
    if [ "$attempt" -lt "$POOL_WAIT_ATTEMPTS" ]; then
      sleep "$WAIT_SECONDS"
      pool_info
    fi
  done
  hold_sidecar
  fail "the pool agnes cannot be used (state ${POOL_STATUS:-missing}, source ${POOL_SOURCE:-unknown}); is its disk attached? Nothing is created in its place"
}

stop_bridge_dnsmasq() {
  python3 - "$NETWORK_DIR" "$1" <<'PY'
import glob
import os
import re
import signal
import sys
import time

folder, which = sys.argv[1:]
wanted = {b"--interface=incusbr0", f"--dhcp-hostsfile={folder}/dnsmasq.hosts".encode()}
recorded = None
try:
    found = re.search(r"^pid: (\d+)$", open(os.path.join(folder, "dnsmasq.pid")).read(), re.M)
    recorded = int(found.group(1)) if found else None
except OSError:
    pass
for path in glob.glob("/proc/[0-9]*"):
    name = os.path.basename(path)
    try:
        handle = os.pidfd_open(int(name))
    except OSError:
        continue
    try:
        args = open(f"/proc/{name}/cmdline", "rb").read().split(b"\0")
        age = time.time() - os.stat(f"/proc/{name}").st_mtime
        here = os.readlink(f"/proc/{name}/ns/net") == os.readlink("/proc/self/ns/net")
        if not here or os.path.basename(os.readlink(f"/proc/{name}/exe")) != "dnsmasq" or not wanted.issubset(args):
            continue
        if which == "orphan" and (int(name) == recorded or age < 30):
            continue
        signal.pidfd_send_signal(handle, signal.SIGTERM)
        print(f"agnes-computers-host: stopped the dnsmasq {name} left over for incusbr0", file=sys.stderr)
    except OSError:
        pass
    finally:
        os.close(handle)
PY
}

network_info() {
  NETWORK_STATUS="$(python3 -c "$INCUS_PY"'
for network in query("/1.0/networks?recursion=1"):
    if network["name"] == "incusbr0":
        print(network["status"] if network["managed"] else "unmanaged")
')"
}

network() {
  local attempt changed=0
  network_info
  if [ "$NETWORK_STATUS" = unmanaged ]; then
    return 0
  fi
  if [ -z "$NETWORK_STATUS" ]; then
    run_incus network create incusbr0 ipv4.address=10.77.0.1/24 ipv4.nat=true ipv6.address=none
    changed=1
    network_info
  fi
  for attempt in $(seq 1 "$NETWORK_WAIT_ATTEMPTS"); do
    if [ "$NETWORK_STATUS" = Created ]; then
      break
    fi
    changed=1
    if [ -n "$(find "$NETWORK_DIR" -maxdepth 1 -name dnsmasq.pid -type f -empty ! -newermt '30 seconds ago' -print -delete)" ]; then
      log "removed the empty dnsmasq.pid of incusbr0, left by a reset, so that Incus can start the network"
    fi
    if [ "$NETWORK_STATUS" = Unavailable ]; then
      stop_bridge_dnsmasq orphan
    fi
    if [ "$attempt" -lt "$NETWORK_WAIT_ATTEMPTS" ]; then
      sleep "$WAIT_SECONDS"
      network_info
    fi
  done
  if [ "$NETWORK_STATUS" != Created ]; then
    fail "the network incusbr0 is in state ${NETWORK_STATUS:-missing}, so no computer could start; see journalctl -u incus"
  fi
  if [ "$changed" = 1 ] && [ -d "$NETWORK_DIR" ]; then
    find "$NETWORK_DIR" -exec sync {} +
  fi
}

default_profile() {
  local devices
  devices="$(run_incus profile device list default)"
  if ! printf '%s\n' "$devices" | grep -qx root; then
    run_incus profile device add default root disk path=/ pool=agnes
  fi
  if ! printf '%s\n' "$devices" | grep -qx eth0; then
    run_incus profile device add default eth0 nic network=incusbr0 name=eth0
  fi
}

guarded_computer_profile() {
  local body existing
  body="$(python3 -c "$INCUS_PY"'
devices = query("/1.0/profiles/default")["devices"]
for device in devices.values():
    if device.get("type") == "nic":
        device["security.port_isolation"] = "true"
print(json.dumps({"name": "agnes-computer", "config": {"boot.autostart": "false"}, "devices": devices}))
')"
  existing="$(run_incus query /1.0/profiles)"
  if grep -q '"/1.0/profiles/agnes-computer"' <<<"$existing"; then
    run_incus query -X PATCH /1.0/profiles/agnes-computer -d "$body" >/dev/null
  else
    run_incus query -X POST /1.0/profiles -d "$body" >/dev/null
  fi
}

rewrite_env() {
  local dropped=$1 new="$ENV_FILE.computers-new"
  shift
  if ! cp -p "$ENV_FILE" "$new" \
    || ! awk -v dropped="$dropped" '$0 !~ dropped' "$ENV_FILE" > "$new" \
    || ! printf '%s\n' "$@" >> "$new" \
    || ! sync "$new" \
    || ! mv "$new" "$ENV_FILE" \
    || ! sync "$APP_DIR"; then
    rm -f "$new"
    fail "cannot rewrite $ENV_FILE; it is left as it was"
  fi
}

compose_profiles() {
  sed -n "s/^COMPOSE_PROFILES=//p" "$ENV_FILE" | tail -n 1 | tr -d "\"' "
}

hold_sidecar() {
  local containers kept
  if grep -Eq "^COMPOSE_PROFILES=(.*[,\"' ])?computers([,\"' ]|\$)" "$ENV_FILE"; then
    kept="$(compose_profiles | tr ',' '\n' | awk '$0 != "" && $0 != "computers"' | paste -sd, -)"
    rewrite_env '^COMPOSE_PROFILES=' "COMPOSE_PROFILES=$kept"
  fi
  containers="$(docker ps -aq --filter "name=^${SIDECAR}\$")"
  if [ -n "$containers" ]; then
    docker rm -f "$SIDECAR" >/dev/null
  fi
}

read_marker() {
  MARKER_UUID=""
  MARKER_BOOT=""
  MARKER_RESET=""
  MARKER_PHASE=""
  if [ -e "$RECOVERY_MARKER" ]; then
    read -r MARKER_UUID MARKER_BOOT MARKER_RESET MARKER_PHASE < "$RECOVERY_MARKER" || true
    if [ -z "$MARKER_PHASE" ]; then
      hold_sidecar
      fail "the recovery marker $RECOVERY_MARKER cannot be read; nothing is changed"
    fi
  fi
}

write_marker() {
  mkdir -p "$COMPUTERS_DIR"
  printf '%s %s %s %s\n' "$1" "$(cat "$BOOT_ID_FILE")" "$2" "$3" > "$RECOVERY_MARKER.new"
  sync "$RECOVERY_MARKER.new"
  mv "$RECOVERY_MARKER.new" "$RECOVERY_MARKER"
  sync "$COMPUTERS_DIR" "$(dirname "$COMPUTERS_DIR")"
  read_marker
}

marker_uuid() {
  local uuid=-
  if [ "$DISK_STATE" = agnes ]; then
    uuid="$(disk_uuid)"
    if [ -z "$uuid" ]; then
      fail "the Computers disk $DISK has no filesystem UUID; it is left untouched"
    fi
  fi
  FOUND_UUID="$uuid"
}

check_marker_disk() {
  local found
  if [ ! -e "$DISK" ]; then
    fail "setting up the pool agnes is not finished and the Computers disk $DISK is not attached"
  fi
  if [ "$MARKER_UUID" = - ]; then
    return 0
  fi
  found="$(disk_uuid)"
  if [ "$found" != "$MARKER_UUID" ]; then
    fail "the Computers disk $DISK is not the one whose recovery was started; it is left untouched"
  fi
}

incus_is_empty() {
  python3 -c "$INCUS_PY"'
held = query("/1.0/storage-pools") + query("/1.0/instances?all-projects=true") + query("/1.0/images?all-projects=true")
held += [n["name"] for n in query("/1.0/networks?recursion=1") if n["managed"] or n["name"] == "incusbr0"]
root = {"type": "disk", "path": "/", "pool": "agnes"}
nic = {"type": "nic", "network": "incusbr0", "name": "eth0"}
for profile in query("/1.0/profiles?recursion=1"):
    computer = profile["name"] == "agnes-computer"
    devices = {"root": root, "eth0": {**nic, "security.port_isolation": "true"} if computer else nic}
    ours = all(devices.get(name) == device for name, device in profile["devices"].items())
    if not ours or profile["name"] not in ("default", "agnes-computer") or profile["config"] not in (({}, {"boot.autostart": "false"}) if computer else ({},)):
        held.append(profile["name"])
held += query("/1.0/network-acls") + query("/1.0/certificates") + [k for k in query("/1.0")["config"] or {} if not k.startswith("volatile.")]
held += [p for p in query("/1.0/projects") if p.rsplit("/", 1)[1] != "default"]
sys.exit(1 if held else 0)
'
}

refuse_reset() {
  fail "the interrupted setup of the pool agnes cannot start over: $1; nothing is changed"
}

mounts_below_incus() {
  findmnt -rn -o TARGET | awk -v top="$INCUS_DIR/" 'index($0, top) == 1' | LC_ALL=C sort -r
}

first_entry() {
  if [ -L "$1" ] || { [ -e "$1" ] && [ ! -d "$1" ]; }; then
    echo "$1"
  elif [ -e "$1" ]; then
    find "$@" -print -quit
  fi
}

kept_below() {
  if [ "$2" = 1 ]; then
    first_entry "$1" -mindepth 1 ! -type d
  else
    first_entry "$1" -mindepth 2
  fi
}

guard_reset() {
  local entry folder source kept depth
  for depth in 1 2; do
    kept="$(kept_below "$INCUS_DIR/backups" "$depth")" || refuse_reset "$INCUS_DIR/backups cannot be read"
    if [ -n "$kept" ]; then
      refuse_reset "Incus holds the backup $kept"
    fi
  done
  if mountpoint -q "$INCUS_DIR"; then
    refuse_reset "$INCUS_DIR is a mount of its own"
  fi
  for entry in "$INCUS_DIR"/storage-pools/* "$INCUS_DIR"/disks/* "$INCUS_DIR"/images/*; do
    if [ -e "$entry" ] && [ "$entry" != "$POOL_DIR" ]; then
      refuse_reset "Incus holds $entry, which is not on the Computers disk"
    fi
  done
  for folder in containers containers-snapshots virtual-machines virtual-machines-snapshots; do
    for entry in "$INCUS_DIR/$folder"/*; do
      if [ -L "$entry" ]; then
        case "$(readlink -m "$entry")" in "$(readlink -m "$POOL_DIR")"/*) continue ;; esac
      fi
      if [ -e "$entry" ] || [ -L "$entry" ]; then
        refuse_reset "Incus holds $entry, which is not on the Computers disk"
      fi
    done
  done
  if mountpoint -q "$POOL_DIR"; then
    source="$(findmnt -no SOURCE "$POOL_DIR" | sed 's/\[.*//')" || refuse_reset "the mounts cannot be listed"
    if [ "$(readlink -f "$source")" != "$(readlink -f "$DISK")" ]; then
      refuse_reset "$POOL_DIR is mounted from $source"
    fi
  else
    for depth in 1 2; do
      kept="$(kept_below "$POOL_DIR" "$depth")" || refuse_reset "$POOL_DIR cannot be read"
      if [ -n "$kept" ]; then
        refuse_reset "$POOL_DIR holds $kept on the boot disk"
      fi
    done
  fi
}

reset_incus() {
  local units unit target aside attempt mounts sockets=""
  guard_reset
  units="$(systemctl list-unit-files --plain --no-legend | awk '$1 ~ /^incus.*[.](socket|service)$/ && $1 !~ /lxcfs/ {print $1}' | LC_ALL=C sort -t. -k2 -r)" \
    || refuse_reset "systemd does not list its units"
  log "the setup of the pool agnes was cut off by a restart; it starts over with a clean Incus"
  for unit in $units; do
    case "$unit" in *.socket) systemctl -q is-active "$unit" </dev/null && sockets="$sockets $unit" ;; esac
    timeout 60 systemctl stop "$unit" </dev/null >&2 || systemctl kill -s KILL "$unit" </dev/null >&2 || true
  done
  for attempt in 1 2 3 4 5 6; do
    pgrep -x incusd >/dev/null || break
    sleep "$attempt"
  done
  if pgrep -x incusd >/dev/null; then
    fail "Incus does not stop, so the setup of the pool agnes cannot start over this tick"
  fi
  mounts="$(mounts_below_incus)" || fail "the mounts cannot be listed, so the setup of the pool agnes cannot start over this tick"
  while read -r target; do
    if [ -n "$target" ] && ! umount "$target"; then
      fail "$target cannot be unmounted, so the setup of the pool agnes cannot start over this tick"
    fi
  done <<<"$mounts"
  mounts="$(mounts_below_incus)" || fail "the mounts cannot be listed, so the setup of the pool agnes cannot start over this tick"
  if [ -n "$mounts" ]; then
    fail "something is still mounted below $INCUS_DIR, so the setup of the pool agnes cannot start over this tick"
  fi
  guard_reset
  stop_bridge_dnsmasq any
  if [ -d "$NET_DIR/incusbr0/bridge" ]; then
    ip link delete incusbr0
  fi
  if [ -d "$INCUS_DIR" ]; then
    aside="$INCUS_DIR.interrupted-$(date -u +%Y%m%dT%H%M%SZ)"
    mv -T "$INCUS_DIR" "$aside"
    log "moved the unfinished Incus state to $aside"
  fi
  mkdir "$INCUS_DIR"
  chmod 0711 "$INCUS_DIR"
  sync "$(dirname "$INCUS_DIR")"
  systemctl reset-failed 'incus*' </dev/null >&2 || true
  write_marker "$MARKER_UUID" "$MARKER_RESET" "$MARKER_PHASE"
  for unit in $sockets; do
    systemctl start "$unit" </dev/null >&2 || true
  done
}

declare_disk() {
  if [ -e "$DISK" ] && [ ! -e "$DISK_EXPECTED" ]; then
    echo attached > "$DISK_EXPECTED"
    sync "$DISK_EXPECTED" "$(dirname "$DISK_EXPECTED")"
  fi
}

prepare_disk() {
  local reset=yes
  declare_disk
  read_marker
  if [ -n "$MARKER_PHASE" ]; then
    hold_sidecar
    check_marker_disk
    if [ "$MARKER_PHASE" = started ] && [ "$MARKER_RESET" = yes ] && [ "$MARKER_BOOT" != "$(cat "$BOOT_ID_FILE")" ]; then
      reset_incus
    fi
    return 0
  fi
  if type -P incus >/dev/null || [ -L "$INCUS_DIR" ] || { [ -e "$INCUS_DIR" ] && [ "$(find "$INCUS_DIR" -mindepth 1 -print -quit || echo unreadable)" ]; } || ! udevadm settle --timeout=60; then
    return 0
  fi
  declare_disk
  if [ -e "$DISK" ]; then
    hold_sidecar
    classify_disk
    marker_uuid
    if [ -e "$NET_DIR/incusbr0" ]; then
      reset=no
    fi
    write_marker "$FOUND_UUID" "$reset" started
  fi
}

settle_devices() {
  if ! udevadm settle --timeout=60; then
    hold_sidecar
    fail "the host's devices did not settle, so it is not known whether the Computers disk is attached"
  fi
}

set_aside_machines() {
  local mount_point
  mount_point="$(mktemp -d)"
  unshare --mount python3 -c "$INCUS_PY"'
import errno, os, stat, time

import yaml

disk, top, low = sys.argv[1], sys.argv[2], int(sys.argv[3])
KINDS = (("containers", "container"), ("virtual-machines", "virtual-machine"))


def folders(*parts):
    path = top
    for part in parts:
        path = os.path.join(path, part)
        try:
            mode = os.lstat(path).st_mode
        except FileNotFoundError:
            return []
        if not stat.S_ISDIR(mode):
            stop(f"{path} on the Computers disk is not a folder; nothing is moved")
    return sorted(e.name for e in os.scandir(path) if e.is_dir(follow_symlinks=False))


def fault(folder, kind, name):
    path = os.path.join(top, folder, name, "backup.yaml")
    try:
        with open(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), encoding="utf-8") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return "its backup.yaml is not a file"
            text = handle.read()
        backup = yaml.safe_load(text)
        if not isinstance(backup, dict):
            return "its backup.yaml is empty or cut off"
        plain = name.split("_", 1)[-1]
        machine, volume, pool = backup.get("container"), backup.get("volume"), backup.get("pool")
        for part in (machine, volume):
            if not isinstance(part, dict) or str(part.get("name")) != plain or part.get("type") != kind:
                return "its backup.yaml is incomplete or belongs to another machine"
        if pool is not None and (pool["name"], pool["driver"]) != ("agnes", "btrfs"):
            return "its backup.yaml names another pool"
        listed = sorted(str(s["name"]) for s in backup.get("snapshots") or [])
        if listed != folders(folder + "-snapshots", name):
            return "its snapshots do not match its backup.yaml"
    except OSError as exc:
        if exc.errno not in (errno.ENOENT, errno.ELOOP, errno.EISDIR):
            stop(f"{path} on the Computers disk cannot be read: {exc.strerror}")
        return "its backup.yaml is missing"
    except (ValueError, TypeError, KeyError, AttributeError, yaml.YAMLError):
        return "its backup.yaml cannot be read"
    return None


known = set()
for machine in query("/1.0/instances?recursion=1&all-projects=true"):
    project = machine.get("project") or "default"
    known.add(machine["name"] if project == "default" else project + "_" + machine["name"])
options = "nosuid,nodev,noexec,subvolid=5"
if subprocess.run(["mount", "-o", options, disk, top], stdin=subprocess.DEVNULL).returncode:
    stop("the Computers disk cannot be mounted to check its machines")
try:
    store = os.path.join(top, "agnes-set-aside")
    for folder in ("agnes-set-aside", "containers-snapshots", "virtual-machines-snapshots", "containers", "virtual-machines", "custom"):
        folders(folder)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())

    def move(folder, name):
        source = os.path.join(top, folder, name)
        if name in folders(folder):
            os.makedirs(store, mode=0o700, exist_ok=True)
            os.rename(source, os.path.join(store, f"{stamp}-{folder}-{name}"))

    try:
        space = os.statvfs(top)
        free = space.f_bavail * space.f_frsize // 2**20
    except OSError:
        free = low
    if free < low:
        warn(f"the Computers disk is full ({free} MiB free); if the recovery stops below, free space on it first")
    for folder in ("containers", "virtual-machines", "custom"):
        for entry in os.scandir(os.path.join(top, folder)):
            if not entry.is_dir(follow_symlinks=False) or (folder == "custom" and "_" not in entry.name):
                stop(f"{folder}/{entry.name} on the Computers disk is not a machine or volume of Incus, so Incus would refuse the whole disk; move it away")
    plan = []
    for folder, kind in KINDS:
        snapshots = folder + "-snapshots"
        names = folders(folder)
        parents = set(folders(snapshots))
        for name in parents.union(names):
            folders(snapshots, name)
        for name in names:
            reason = fault(folder, kind, name)
            if reason and name in known:
                stop(f"the machine {name} cannot be recovered ({reason}), but Incus already has one of that name; nothing is moved")
            if reason:
                plan.append((folder, name, f"the machine {name} cannot be recovered ({reason}); it was moved to agnes-set-aside on the Computers disk, and its home is kept"))
                if name in parents:
                    plan.append((snapshots, name, None))
        for name in sorted(parents.difference(names)):
            if not folders(snapshots, name):
                continue
            if name in known:
                stop(f"Incus has the machine {name}, but the Computers disk holds only its snapshots; nothing is moved")
            plan.append((snapshots, name, f"the snapshots of the missing machine {name} were moved to agnes-set-aside on the Computers disk"))
    for folder, name, message in plan:
        move(folder, name)
        if message:
            warn(message)
    subprocess.run(["btrfs", "filesystem", "sync", top], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, check=True)
finally:
    subprocess.run(["umount", top], stdin=subprocess.DEVNULL, check=True)
' "$DISK" "$mount_point" "$POOL_LOW_MIB"
  rmdir "$mount_point"
}

check_records() {
  python3 -c "$INCUS_PY"'
import os

incus, pool = sys.argv[1:]
missing = []
machines = set()
for machine in query("/1.0/instances?recursion=1&all-projects=true"):
    project = machine.get("project") or "default"
    machines.add(machine["name"] if project == "default" else project + "_" + machine["name"])


def stored(kind):
    names = set()
    for volume in query(f"/1.0/storage-pools/agnes/volumes/{kind}?recursion=1&all-projects=true"):
        if "/" not in volume["name"]:
            project = volume.get("project") or "default"
            prefix = "" if project == "default" and kind != "custom" else project + "_"
            names.add(prefix + volume["name"])
    return names


for folder, kind in (("containers", "container"), ("virtual-machines", "virtual-machine"), ("custom", "custom")):
    top = os.path.join(pool, folder)
    records = stored(kind)
    for name in sorted(os.listdir(top)):
        if name not in records:
            missing.append(f"the storage record of {folder}/{name}")
        if kind == "custom":
            continue
        if name not in machines:
            missing.append(f"the machine record of {name}")
        links = [folder]
        if os.path.isdir(os.path.join(pool, folder + "-snapshots", name)) and os.listdir(os.path.join(pool, folder + "-snapshots", name)):
            links.append(folder + "-snapshots")
        for link in links:
            path = os.path.join(incus, link, name)
            if not os.path.islink(path) or os.path.realpath(path) != os.path.realpath(os.path.join(pool, link, name)):
                missing.append("the link " + path)
if missing:
    stop("the recovery left out " + ", ".join(missing))
' "$INCUS_DIR" "$POOL_DIR"
}

unknown_volumes() {
  local answer
  answer="$(run_incus query -X POST /internal/recover/validate -d "$1")" || fail "Incus cannot check the volumes on the Computers disk"
  python3 -c "$INCUS_PY"'
found = json.load(sys.stdin)
if found["DependencyErrors"]:
    stop("recovering the pool needs: " + "; ".join(found["DependencyErrors"]))
print(len(found["UnknownVolumes"] or []))
' <<<"$answer"
}

volume_repairs() {
  python3 -c "$INCUS_PY"'
import os

pool, uuid = sys.argv[1:]


def read_range(path):
    for line in open(path):
        name, base, count = line.strip().split(":")
        if name == "root" and int(count) >= 65536:
            return int(base), int(count)
    stop("no usable root line in " + path)


def host_map():
    (uid, uids), (gid, gids) = read_range("/etc/subuid"), read_range("/etc/subgid")
    return json.dumps(
        [
            {"Isuid": True, "Isgid": False, "Hostid": uid, "Nsid": 0, "Maprange": uids},
            {"Isuid": False, "Isgid": True, "Hostid": gid, "Nsid": 0, "Maprange": gids},
        ]
    )


def covers(text, owner):
    return any(e["Isuid"] and e["Hostid"] <= owner < e["Hostid"] + e["Maprange"] for e in json.loads(text))


def machine_map(config):
    for key in ("volatile.last_state.idmap", "volatile.idmap.current", "volatile.idmap.next"):
        if json.loads(config.get(key) or "[]"):
            return config[key]


homes = [
    v
    for v in query("/1.0/storage-pools/agnes/volumes/custom?recursion=1")
    if "/" not in v["name"] and v["content_type"] == "filesystem"
]
if not homes:
    sys.exit(0)
maps, virtual = {}, set()
for machine in query("/1.0/instances?recursion=1"):
    for device in machine["devices"].values():
        if device.get("type") != "disk" or device.get("pool") != "agnes" or not device.get("source"):
            continue
        if machine["type"] == "virtual-machine":
            virtual.add(device["source"])
        else:
            maps[device["source"]] = machine_map(machine["config"])
groups = f"/sys/fs/btrfs/{uuid}/qgroups"
limited = os.path.isdir(groups)
if not limited:
    shown = subprocess.run(
        ["btrfs", "qgroup", "show", pool], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        env={**os.environ, "LC_ALL": "C"},
    )
    if shown.returncode == 0 or b"quotas not enabled" not in shown.stderr:
        stop("cannot read the size limits of the pool agnes")
    warn("the pool has no btrfs quotas, so its volumes keep no size limit")


def size_limit(path):
    root = subprocess.run(
        ["btrfs", "inspect-internal", "rootid", path], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, check=True
    ).stdout.decode().strip()
    group = f"{groups}/0_{root}"
    if not os.path.isdir(group):
        return 0
    flags, limit = (int(open(os.path.join(group, name)).read()) for name in ("limit_flags", "max_referenced"))
    return limit if flags & 1 else 0


for home in homes:
    name, config = home["name"], home["config"]
    path = os.path.join(pool, "custom", "default_" + name)
    owner = os.lstat(path).st_uid
    if name not in virtual and not config.get("volatile.idmap.last"):
        known = maps.get(name)
        if not known or not covers(known, owner):
            known = host_map()
        if covers(known, owner):
            print(name, "volatile.idmap.last", known, sep="\t")
        elif owner >= 65536:
            warn(f"the volume {name} belongs to uid {owner}, which no known id range covers; its owner mapping is not restored")
    if not config.get("size"):
        limit = size_limit(path) if limited else 0
        if not limit:
            warn(f"the volume {name} has no size limit on the disk, so it gets none")
        else:
            print(name, "size", f"{limit}B", sep="\t")
' "$POOL_DIR" "$MARKER_UUID"
}

repair_volumes() {
  local repairs volume key value
  repairs="$(volume_repairs)"
  if [ -z "$repairs" ]; then
    return 0
  fi
  while IFS=$'\t' read -r volume key value; do
    run_incus storage volume set agnes "$volume" "$key" "$value"
  done <<<"$repairs"
}

check_snapshots() {
  python3 -c "$INCUS_PY"'
import os

pool = sys.argv[1]
machines = {}
for machine in query("/1.0/instances?recursion=2&all-projects=true"):
    project = machine.get("project") or "default"
    name = machine["name"] if project == "default" else project + "_" + machine["name"]
    machines[name] = {s["name"].rsplit("/", 1)[-1] for s in machine.get("snapshots") or []}


def home_snapshots(parent):
    project, name = parent.split("_", 1)
    listed = query(f"/1.0/storage-pools/agnes/volumes/custom/{name}/snapshots?project={project}")
    return {url.split("?")[0].rsplit("/", 1)[-1] for url in listed}


missing = []
for folder, registered in (
    ("containers-snapshots", lambda parent: machines.get(parent, set())),
    ("virtual-machines-snapshots", lambda parent: machines.get(parent, set())),
    ("custom-snapshots", home_snapshots),
):
    top = os.path.join(pool, folder)
    for parent in sorted(os.listdir(top)) if os.path.isdir(top) else []:
        on_disk = set(os.listdir(os.path.join(top, parent)))
        if on_disk:
            missing += [f"{folder}/{parent}/{name}" for name in sorted(on_disk - registered(parent))]
if missing:
    stop("snapshots on the Computers disk were not imported: " + ", ".join(missing))
' "$POOL_DIR"
}

known_images() {
  python3 -c "$INCUS_PY"'
for image in query("/1.0/images?recursion=1&all-projects=true"):
    print(image["fingerprint"])
for url in query("/1.0/storage-pools/agnes/volumes/image"):
    print(url.rsplit("/", 1)[1][:64])
'
}

prune_images() {
  local known path name found
  if [ -L "$POOL_DIR/images" ]; then
    return 1
  fi
  if [ "$(image_wanted)" = pinned ]; then
    log "computers.image is pinned, so the images left on the Computers disk stay"
    return 0
  fi
  exec 8>"$IMAGE_LOCK" || return 1
  if ! flock -n 8; then
    log "an image is being built; the images left on the Computers disk stay"
    return 0
  fi
  found=("$POOL_DIR"/images/*)
  if ! known="$(known_images)"; then
    log "cannot list the images Incus knows; the images left on the Computers disk stay"
    return 0
  fi
  for path in "${found[@]}"; do
    name="${path##*/}"
    if [ -L "$path" ] || [ ! -d "$path" ] || [[ ! "$name" =~ ^[0-9a-f]{64}(_(btrfs|ext4|xfs))?$ ]]; then
      continue
    fi
    if grep -qxF "${name:0:64}" <<<"$known"; then
      continue
    fi
    timeout "$INCUS_TIMEOUT" btrfs property set -ts "$path" ro false >/dev/null 2>&1 || true
    if timeout "$INCUS_TIMEOUT" btrfs subvolume delete "$path" >/dev/null 2>&1; then
      log "deleted the image $name that the replaced host left on the Computers disk"
    else
      log "cannot delete the image $name that the replaced host left on the Computers disk"
    fi
  done
}

require_incus_version() {
  python3 -c "$INCUS_PY"'
running = query("/1.0")["environment"]["server_version"]
if [int(part) for part in running.split(".")] < [int(part) for part in sys.argv[1].split(".")]:
    stop(f"Incus {running} cannot run computers; the pool needs at least {sys.argv[1]}")
' "$INCUS_MINIMUM"
}

require_pool_on_disk() {
  if ! pool_on_disk || { [ "$MARKER_UUID" != - ] && [ "$(disk_uuid)" != "$MARKER_UUID" ]; }; then
    fail "the pool agnes is not on the Computers disk whose recovery was started (its source is ${POOL_SOURCE:-unknown})"
  fi
}

finish_recovery() {
  if [ "$MARKER_PHASE" != verified ]; then
    return 0
  fi
  sync -f /etc /usr/local/sbin "$INCUS_DIR"
  run_incus query -X PATCH /1.0/profiles/agnes-computer -d '{"config":{"boot.autostart":""}}' >/dev/null
  sync -f "$INCUS_DIR"
  rm "$RECOVERY_MARKER"
  sync "$COMPUTERS_DIR"
  MARKER_PHASE=""
  log "recovered the pool agnes from $DISK"
}

recover_pool() {
  local body known='{"pools":[{"name":"agnes"}]}' unknown
  hold_sidecar
  require_incus_version
  check_marker_disk
  if [ -z "$POOL_STATUS" ] && [ "$MARKER_UUID" = - ]; then
    classify_disk
    if [ "$DISK_STATE" = blank ]; then
      run_incus storage create agnes btrfs "source=$DISK"
      pool_info
    fi
  fi
  if [ -n "$POOL_STATUS" ]; then
    require_pool_on_disk
    await_pool
    require_pool_on_disk
  fi
  if [ "$MARKER_UUID" = - ]; then
    DISK_STATE=agnes
    marker_uuid
    write_marker "$FOUND_UUID" "$MARKER_RESET" "$MARKER_PHASE"
  fi
  log "recovering the pool agnes from $DISK"
  network
  default_profile
  guarded_computer_profile
  body="$known"
  if [ -z "$POOL_STATUS" ]; then
    check_marker_disk
    set_aside_machines
    body="{\"pools\":[{\"name\":\"agnes\",\"driver\":\"btrfs\",\"config\":{\"source\":\"$DISK\"}}]}"
  fi
  unknown="$(unknown_volumes "$body")"
  if [ -z "$POOL_STATUS" ] || [ "$unknown" != 0 ]; then
    if ! timeout "$INCUS_IMPORT_TIMEOUT" incus query -X POST /internal/recover/import -d "$body" </dev/null >/dev/null; then
      fail "Incus cannot import the pool agnes from the Computers disk"
    fi
  fi
  pool_info
  if [ "$POOL_STATUS" != Created ]; then
    fail "the import left the pool agnes in state ${POOL_STATUS:-missing}"
  fi
  require_pool_on_disk
  unknown="$(unknown_volumes "$known")"
  if [ "$unknown" != 0 ]; then
    fail "$unknown volumes on the Computers disk were not imported"
  fi
  check_records
  check_snapshots
  repair_volumes
  (prune_images) || log "could not clean up the images left on the Computers disk"
  sync -f "$POOL_DIR"
  sync -f "$INCUS_DIR"
  write_marker "$MARKER_UUID" "$MARKER_RESET" verified
}

pool() {
  local reset=no
  pool_info
  if [ -z "$POOL_STATUS" ]; then
    settle_devices
  fi
  if [ "$MARKER_PHASE" = verified ]; then
    require_incus_version
    require_pool_on_disk
    await_pool
    require_pool_on_disk
    grow_pool
  elif [ -n "$MARKER_PHASE" ]; then
    recover_pool
    grow_pool
  elif [ -z "$POOL_STATUS" ] && [ ! -e "$DISK" ] && [ -e "$DISK_EXPECTED" ]; then
    hold_sidecar
    fail "this host is set up with a Computers disk (per $DISK_EXPECTED), but $DISK is not attached; no pool is created on the boot disk"
  elif [ -z "$POOL_STATUS" ] && [ ! -e "$DISK" ]; then
    create_loop_pool
  elif [ -z "$POOL_STATUS" ]; then
    hold_sidecar
    classify_disk
    marker_uuid
    if incus_is_empty; then
      reset=yes
    fi
    write_marker "$FOUND_UUID" "$reset" started
    recover_pool
    grow_pool
  else
    await_pool
    if [ -e "$DISK" ]; then
      grow_pool
    fi
  fi
}

preseed() {
  pool
  network
  default_profile
}

egress() {
  local changed=1
  put /usr/local/sbin/agnes-incus-forward '#!/bin/sh
set -e
uplink="$(ip -o route show default | awk '"'"'{print $5; exit}'"'"')"
[ -n "$uplink" ]
rules="$(iptables -w 10 -S DOCKER-USER)"
swap="$(printf "%s\n" "$rules" | sed -n -e "s/^-A \(DOCKER-USER -i incusbr0 -j ACCEPT\)$/-D \1/p" -e "s/^-A \(DOCKER-USER -d 169[.]254[.]169[.]254\/32 -i incusbr0 -j REJECT .*\)$/-D \1/p"
iptables -w 10 -C DOCKER-USER -i incusbr0 -o "$uplink" -j ACCEPT 2>/dev/null || echo "-I DOCKER-USER -i incusbr0 -o $uplink -j ACCEPT"
iptables -w 10 -C DOCKER-USER -o incusbr0 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT 2>/dev/null || echo "-I DOCKER-USER -o incusbr0 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT")"
printf "%s\n" "*filter" "$swap" "-I DOCKER-USER -d 169.254.169.254/32 -i incusbr0 -j REJECT --reject-with icmp-port-unreachable" COMMIT | iptables-restore -w 10 -n' && changed=0
  chmod 0755 /usr/local/sbin/agnes-incus-forward
  put /etc/systemd/system/agnes-incus-forward.service "[Unit]
Description=Let Incus instances reach the network past Docker's FORWARD policy, egress only, never the cloud metadata server
After=docker.service
Before=incus.service
Requires=docker.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/sbin/agnes-incus-forward

[Install]
WantedBy=multi-user.target" && changed=0
  if [ "$changed" = 0 ] || ! systemctl -q is-enabled agnes-incus-forward.service; then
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
  local gid profiles wanted
  gid="$(getent group incus-admin | cut -d: -f3)"
  if [ -z "$gid" ]; then
    log "the incus-admin group is missing"
    exit 1
  fi
  profiles="$(compose_profiles)"
  case ",$profiles," in
    *,computers,*) wanted="$profiles" ;;
    *) wanted="${profiles:+$profiles,}computers" ;;
  esac
  if grep -qxF "INCUS_GID=$gid" "$ENV_FILE" && grep -qxF "COMPOSE_PROFILES=$wanted" "$ENV_FILE"; then
    return 1
  fi
  rewrite_env '^(INCUS_GID|COMPOSE_PROFILES)=' "INCUS_GID=$gid" "COMPOSE_PROFILES=$wanted"
}

sidecar() {
  local restart=$1
  if [ -z "$(docker ps -q --filter "name=^${SIDECAR}\$" --filter status=running)" ] || [ "$restart" = 0 ]; then
    (cd "$APP_DIR" && docker compose --profile computers up -d --no-deps --force-recreate computers-runner)
  fi
}

image_current() {
  local flavour=$1 release=$2 sha=$3 name kind aliases
  aliases="$(run_incus image alias list --format csv | cut -d, -f1)" || return 2
  while read -r name; do
    case "$name" in agnes-computer/*) ;; *) continue ;; esac
    case "$name" in */container) kind=container ;; *) kind=vm ;; esac
    [ "$kind" = "$flavour" ] || continue
    name="${name#agnes-computer/}"
    name="${name%/container}"
    [ "${name%%[+_]*}" = "$release" ] || continue
    [ "$(cat "$IMAGE_DIR/sha-$name-$flavour" 2>/dev/null)" = "$sha" ] && return 0
  done <<<"$aliases"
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
  local current=0
  image_current "$flavour" "$release" "$sha" || current=$?
  if [ "$current" = 2 ]; then
    log "cannot list the computer images; none is built this tick"
    exec 9>&-
    return 0
  fi
  if [ "$current" = 0 ] \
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
        echo "$(date -u +%FT%TZ) published $alias"
        if ! aliases=$(timeout 120 incus image alias list --format csv </dev/null); then
          echo "$(date -u +%FT%TZ) cannot list the images, so the older ones stay"
          aliases=
        fi
        printf "%s\n" "$aliases" | cut -d, -f1 | while read -r old; do
          case "$old" in "$alias") continue ;; agnes-computer/*) ;; *) continue ;; esac
          case "$old" in */container) kind=container ;; *) kind=vm ;; esac
          if [ "$kind" = "$flavour" ]; then
            if timeout 120 incus image delete "$old" </dev/null; then
              echo "$(date -u +%FT%TZ) deleted the older image $old"
            else
              echo "$(date -u +%FT%TZ) cannot delete the older image $old"
            fi
          fi
        done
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
  prepare_disk
  install_incus && restart=0
  running_incus && restart=0
  preseed
  egress
  data_nosuid
  finish_recovery
  env_lines && restart=0
  sidecar "$restart"
  image
}

main "$@"
