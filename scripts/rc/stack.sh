#!/usr/bin/env bash
set -euo pipefail
umask 077

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMPOSE_FILE="${HERE}/../../tests/remote/stack/docker-compose.yml"
PORT="${AGNES_RC_PORT:-8000}"
READY_TIMEOUT_S="${RC_STACK_READY_TIMEOUT_S:-300}"
STATE_DIR="${AGNES_RC_STATE_DIR:-${RUNNER_TEMP:-${TMPDIR:-/tmp}}/agnes-rc-stack}"
STATE_FILE="${STATE_DIR}/stack.env"

compose() {
  docker compose -f "${COMPOSE_FILE}" --env-file "${STATE_FILE}" "$@"
}

usage() {
  echo "usage: stack.sh up <image ref> | swap <image ref> | down" >&2
  echo "up and swap need AGNES_RC_POSTGRES_IMAGE, the agnes-releases postgres reference" >&2
  exit 2
}

require_image() {
  if [ -z "${1:-}" ]; then
    usage
  fi
  export AGNES_RC_IMAGE="$1"
  : "${AGNES_RC_POSTGRES_IMAGE:?set AGNES_RC_POSTGRES_IMAGE to the agnes-releases postgres reference}"
}

write_state() {
  mkdir -p "${STATE_DIR}"
  chmod 700 "${STATE_DIR}"
  local fernet
  fernet="$(openssl rand -base64 32 | tr '+/' '-_')"
  {
    echo "AGNES_RC_PG_PASSWORD=$(openssl rand -hex 24)"
    echo "AGNES_RC_JWT_SECRET=$(openssl rand -hex 32)"
    echo "AGNES_RC_VAULT_KEY=${fernet}"
    echo "AGNES_RC_ADMIN_EMAIL=rc-admin@example.com"
    echo "AGNES_RC_ADMIN_PASSWORD=$(openssl rand -hex 24)"
    echo "AGNES_RC_RUNNER_TOKEN=$(openssl rand -hex 32)"
    echo "AGNES_RC_PORT=${PORT}"
  } > "${STATE_FILE}"
  chmod 600 "${STATE_FILE}"
}

require_state() {
  if [ ! -f "${STATE_FILE}" ]; then
    echo "no stack state at ${STATE_FILE}; run stack.sh up first" >&2
    exit 1
  fi
  PORT="$(sed -n 's/^AGNES_RC_PORT=//p' "${STATE_FILE}")"
}

wait_ready() {
  local deadline=$((SECONDS + READY_TIMEOUT_S))
  until curl -fsS "http://127.0.0.1:${PORT}/api/health" >/dev/null 2>&1; do
    if [ "${SECONDS}" -ge "${deadline}" ]; then
      echo "stack did not become ready within ${READY_TIMEOUT_S}s" >&2
      compose logs --tail 80 agnes migrate >&2 || true
      exit 1
    fi
    sleep 2
  done
}

allow_password_login() {
  compose exec -T agnes python - <<'PY'
import os
import sys

from src.repositories import users_repo

repo = users_repo()
user = repo.get_by_email_ci(os.environ["SEED_ADMIN_EMAIL"])
if user is None:
    sys.exit("seeded admin is missing")
repo.update(id=user["id"], must_change_password=False)
PY
}

cmd="${1:-}"
case "${cmd}" in
  up)
    require_image "${2:-}"
    if [ ! -f "${STATE_FILE}" ]; then
      write_state
    fi
    compose up -d --pull always --wait --wait-timeout "${READY_TIMEOUT_S}" agnes
    wait_ready
    allow_password_login
    ;;
  swap)
    require_image "${2:-}"
    require_state
    compose pull migrate agnes apps-runner
    compose stop agnes
    compose run --rm --no-deps migrate
    compose up -d --force-recreate --wait --wait-timeout "${READY_TIMEOUT_S}" agnes apps-runner
    wait_ready
    ;;
  down)
    require_state
    export AGNES_RC_IMAGE="${AGNES_RC_IMAGE:-down}"
    export AGNES_RC_POSTGRES_IMAGE="${AGNES_RC_POSTGRES_IMAGE:-down}"
    compose down --volumes --remove-orphans
    rm -rf "${STATE_DIR}"
    ;;
  *)
    usage
    ;;
esac
