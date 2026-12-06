#!/usr/bin/env bash
set -euo pipefail

action="$1"
suite="$2"
shift 2

case "${action}" in
  install)
    uv venv -q --python "$1" "${suite}/venv"
    INSTALL_PYTHON="${suite}/venv/bin/python" scripts/ci/install-from-lock.sh dev server > "${suite}/install.log" 2>&1 \
      || { cat "${suite}/install.log" >&2; exit 3; }
    ;;
  run)
    PATH="${suite}/venv/bin:${PATH}"
    exec "$@"
    ;;
  *)
    echo "unknown action ${action}" >&2
    exit 2
    ;;
esac
