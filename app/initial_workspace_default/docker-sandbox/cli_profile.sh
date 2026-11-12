if [ "${VIRTUAL_ENV:-}" = "/opt/agnes-cli/venv" ] && [ -x "/opt/agnes-cli/venv/bin/agnes" ]; then
    export PATH="/opt/agnes-cli/venv/bin:$PATH"
fi
