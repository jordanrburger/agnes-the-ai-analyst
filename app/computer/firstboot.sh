#!/usr/bin/env bash
set -euo pipefail

ENV_FILE=/etc/agnes-computer/env
AGENT_USER=agent
SOCKET=/dev/incus/sock

if [[ -f "$ENV_FILE" ]]; then
    set -a
    . "$ENV_FILE"
    set +a
fi

answered=0
requested=""
for _ in $(seq 1 10); do
    if [[ -S "$SOCKET" ]]; then
        code="$(curl -s --max-time 3 --unix-socket "$SOCKET" -o /run/agnes-uid.body -w '%{http_code}' http://custom/1.0/config/user.agnes.uid || true)"
        if [[ "$code" == 200 ]]; then
            requested="$(tr -d '[:space:]' < /run/agnes-uid.body)"
            answered=1
            break
        fi
        if [[ "$code" == 404 ]]; then
            answered=1
            break
        fi
    fi
    sleep 1
done
rm -f /run/agnes-uid.body

if [[ "$answered" == 1 ]]; then
    target_uid="${requested:-1000}"
    if [[ ! "$target_uid" =~ ^[0-9]+$ ]] || (( target_uid < 1 || target_uid > 65533 )); then
        echo "agnes-computer-firstboot: refusing user.agnes.uid '$target_uid' (must be 1 to 65533)" >&2
        exit 1
    fi
    holder="$(getent passwd "$target_uid" | cut -d: -f1 || true)"
    if [[ -n "$holder" && "$holder" != "$AGENT_USER" ]]; then
        echo "agnes-computer-firstboot: uid $target_uid is already held by '$holder'" >&2
        exit 1
    fi
    current_uid="$(id -u "$AGENT_USER")"
    if [[ "$current_uid" != "$target_uid" ]]; then
        usermod -u "$target_uid" "$AGENT_USER"
        chown -R -h "$target_uid" "/home/$AGENT_USER" /opt/agnes-runner
    fi
else
    echo "agnes-computer-firstboot: the Incus guest API did not answer, leaving the agent uid as it is" >&2
fi

install -d -o "$AGENT_USER" -g "$AGENT_USER" -m 0750 "/home/$AGENT_USER"
chown "$AGENT_USER:$AGENT_USER" "/home/$AGENT_USER"
install -d -o "$AGENT_USER" -g "$AGENT_USER" -m 0755 /work
chown "$AGENT_USER:$AGENT_USER" /opt/agnes-runner /opt/agnes-runner/.venv
chown "$AGENT_USER:$AGENT_USER" /work

install -d -m 0755 /etc/docker
python3 - <<'PY'
import json
import os

proxies = {}
for key, name in (("http-proxy", "HTTP_PROXY"), ("https-proxy", "HTTPS_PROXY"), ("no-proxy", "NO_PROXY")):
    value = os.environ.get(name, "")
    if value:
        proxies[key] = value

path = "/etc/docker/daemon.json"
try:
    with open(path) as handle:
        config = json.load(handle)
except (OSError, ValueError):
    config = {}
if proxies:
    config["proxies"] = proxies
else:
    config.pop("proxies", None)
descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
os.fchmod(descriptor, 0o600)
with os.fdopen(descriptor, "w") as handle:
    json.dump(config, handle, indent=2)
    handle.write("\n")
PY
