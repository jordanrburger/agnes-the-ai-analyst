#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

CORE_MODULES=(
    app/agent_templates
    app/agnes_features
    app/computer
    app/observability
    connectors/keboola/storage_api.py
    services/kai_engine_stub
    services/scheduler
    services/session_collector
    services/teams_bot
    src/agent_chat_setup
    src/agent_exchanges
    src/agent_handoffs
    src/agent_tasks
    src/chief_of_staff
    src/computers
    src/directory
    src/facts
    src/google_chat
    src/ops_export
    src/personal_agent
    src/search
    src/session_analysis
    src/sharepoint_access
)

if [ -x ".venv/bin/mypy" ]; then
    MYPY=(.venv/bin/mypy)
elif command -v mypy >/dev/null 2>&1; then
    MYPY=(mypy)
elif command -v uv >/dev/null 2>&1; then
    MYPY=(uv run --frozen --quiet mypy)
else
    echo "typecheck-core: mypy not found. Install the dev extra:" >&2
    echo "    uv sync --frozen --extra dev" >&2
    exit 127
fi

if [ "${1:-}" = "--list" ]; then
    printf '%s\n' "${CORE_MODULES[@]}"
    exit 0
fi

echo "typecheck-core: checking ${#CORE_MODULES[@]} path(s)"
"${MYPY[@]}" "${CORE_MODULES[@]}"
