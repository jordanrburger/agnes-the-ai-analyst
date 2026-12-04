#!/usr/bin/env bash
set -euo pipefail

if [ -z "${BROWSER_IMAGE:-}" ]; then
  exec "$@"
fi

suite="${RUNNER_TEMP}/browser-suite"
inner="${GITHUB_WORKSPACE}/scripts/rc/browser_suite.sh"
base=(docker run --rm --network host --user "$(id -u):$(id -g)" -e HOME=/tmp
  -e "UV_PYTHON_INSTALL_DIR=${suite}/python"
  -v "$(command -v uv):/usr/local/bin/uv:ro"
  -v "${suite}:${suite}"
  -w "${PWD}")

if [ ! -x "${suite}/venv/bin/python" ]; then
  mkdir -p "${suite}"
  "${base[@]}" -v "${GITHUB_WORKSPACE}:${GITHUB_WORKSPACE}:ro" \
    "${BROWSER_IMAGE}" "${inner}" install "${suite}" "${RC_BROWSER_PYTHON}"
fi

passed=(-e CI -e GITHUB_ACTIONS)
while IFS= read -r name; do
  passed+=(-e "${name}")
done < <(compgen -e | grep -E '^AGNES_')

exec "${base[@]}" -v "${GITHUB_WORKSPACE}:${GITHUB_WORKSPACE}" "${passed[@]}" \
  "${BROWSER_IMAGE}" "${inner}" run "${suite}" "$@"
