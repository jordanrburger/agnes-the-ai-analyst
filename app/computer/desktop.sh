#!/usr/bin/env bash
set -euo pipefail

ENV_FILE=/etc/agnes-computer/env
WALLPAPER=/run/agnes-computer/wallpaper.png
LAUNCHER_FLAG=/etc/agnes-computer/launcher
PANEL=/opt/agnes-computer/tint2rc
export DISPLAY=:99

install -d -m 0700 "$(dirname "$ENV_FILE")"
touch "$ENV_FILE"
chmod 600 "$ENV_FILE"
set -a
. "$ENV_FILE"
set +a

if [[ -z "${COMPUTER_ACCESS_TOKEN:-}" ]]; then
    COMPUTER_ACCESS_TOKEN="$(openssl rand -hex 32)"
    if [[ -s "$ENV_FILE" && -n "$(tail -c 1 "$ENV_FILE")" ]]; then
        printf '\n' >> "$ENV_FILE"
    fi
    printf 'COMPUTER_ACCESS_TOKEN=%s\n' "$COMPUTER_ACCESS_TOKEN" >> "$ENV_FILE"
fi

export COMPUTER_ACCESS_TOKEN

rm -f /tmp/.X99-lock /tmp/.X11-unix/X99

pids=()
Xvfb "$DISPLAY" -screen 0 1280x800x24 -nolisten tcp -ac &
pids+=($!)
for _ in $(seq 1 100); do
    if xdpyinfo -display "$DISPLAY" >/dev/null 2>&1; then
        break
    fi
    sleep 0.1
done

openbox &
pids+=($!)
x11vnc -display "$DISPLAY" -forever -shared -nopw -localhost -rfbport 5900 -quiet -noxdamage &
pids+=($!)
websockify --web /usr/share/novnc --web-auth --auth-plugin BasicHTTPAuth --auth-source "agnes:${COMPUTER_ACCESS_TOKEN}" \
    "0.0.0.0:6080" "127.0.0.1:5900" &
pids+=($!)
python3 /opt/agnes-computer/computer-agent.py &
pids+=($!)
(
    timeout 20 python3 /opt/agnes-computer/wallpaper.py "$WALLPAPER" || true
    for socket in /tmp/.X11-unix/X*; do
        DISPLAY=":${socket##*X}" timeout 5 feh --no-fehbg --bg-fill "$WALLPAPER" || true
    done
    if [[ ! -e "$LAUNCHER_FLAG" ]]; then
        bare=/run/agnes-computer/tint2rc
        if sed 's/^panel_items = .*/panel_items = TC/' "$PANEL" > "$bare" 2>/dev/null; then
            PANEL="$bare"
        fi
    fi
    while true; do
        tint2 -c "$PANEL" >/dev/null 2>&1 || true
        sleep 2
    done
) &

wait -n "${pids[@]}" || true
exit 1
