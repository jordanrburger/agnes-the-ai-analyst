#!/usr/bin/env bash
set -euo pipefail

if [ -z "${BROWSER_IMAGE:-}" ]; then
  exec "$@"
fi

passed=()
while IFS= read -r name; do
  passed+=(-e "${name}")
done < <(compgen -e | grep -E '^(AGNES_|CI$|GITHUB_|RUNNER_)')

exec docker run --rm --network host \
  --user "$(id -u):$(id -g)" -e HOME=/tmp "${passed[@]}" \
  -v "$(command -v uv):/usr/local/bin/uv:ro" \
  -v "${GITHUB_WORKSPACE}:${GITHUB_WORKSPACE}" -w "${PWD}" \
  "${BROWSER_IMAGE}" bash -c '
    set -euo pipefail
    uv venv -q /tmp/venv --python /usr/local/bin/python
    INSTALL_PYTHON=/tmp/venv/bin/python scripts/ci/install-from-lock.sh dev server > /tmp/install.log 2>&1 \
      || { cat /tmp/install.log >&2; exit 3; }
    PATH="/tmp/venv/bin:${PATH}" exec "$@"
  ' bash "$@"
