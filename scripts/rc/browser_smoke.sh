#!/usr/bin/env bash
set -euo pipefail

docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -e PLAYWRIGHT_VERSION \
  -v "$(command -v uv):/usr/local/bin/uv:ro" \
  -v "$(cd "$(dirname "$0")" && pwd)/browser_smoke.py:/smoke.py:ro" \
  "$1" uv run -q --no-project --python "${RC_BROWSER_PYTHON}" --with "playwright==${PLAYWRIGHT_VERSION}" python /smoke.py
