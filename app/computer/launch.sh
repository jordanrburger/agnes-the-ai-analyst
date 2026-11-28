#!/usr/bin/env bash
set -u

AGENT_USER=agent
AGENT_HOME=/home/agent
SRC=/opt/agnes-computer

agent_env=(
    "HOME=$AGENT_HOME" "USER=$AGENT_USER" "LOGNAME=$AGENT_USER" "SHELL=/bin/bash"
    "PATH=/usr/local/bin:/usr/bin:/bin" "DISPLAY=${DISPLAY:-:99}" "LANG=C.UTF-8" "TERM=xterm-256color"
    "PLAYWRIGHT_BROWSERS_PATH=/ms-playwright"
)
proxy_env=()
for name in HTTP_PROXY HTTPS_PROXY NO_PROXY http_proxy https_proxy no_proxy; do
    if [[ -n "${!name:-}" ]]; then
        proxy_env+=("$name=${!name}")
    fi
done

as_agent() {
    if [[ "$(id -u)" == 0 ]]; then
        setpriv --reuid="$AGENT_USER" --regid="$AGENT_USER" --init-groups -- env -i "${agent_env[@]}" "$@"
    else
        env -i "${agent_env[@]}" "$@"
    fi
}

cd "$AGENT_HOME" 2>/dev/null || cd /

case "${1:-}" in
    browser)
        if ! as_agent python3 "$SRC/owner-browser.py" --saved; then
            as_agent xmessage -center -title Browser -buttons OK \
                "The browser did not open. Hand back, then Take control again to open it." || true
        fi
        ;;
    terminal)
        agent_env+=("${proxy_env[@]}")
        as_agent xterm -u8 -title Terminal -geometry 100x28 -fa "DejaVu Sans Mono" -fs 11 \
            -bg "#1b2030" -fg "#e6e9f0" -xrm "XTerm*selectToClipboard: true" -xrm "XTerm*scrollBar: false" \
            -e bash -l || true
        ;;
esac
exit 0
