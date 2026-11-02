#!/usr/bin/env bash
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMPOSE_FILE="${HERE}/../../tests/remote/stack/docker-compose.yml"
PORT="${AGNES_RC_PORT:-8000}"
READY_TIMEOUT_S="${RC_STACK_READY_TIMEOUT_S:-300}"

compose() {
  docker compose -f "${COMPOSE_FILE}" "$@"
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
import sys

from src.repositories import users_repo

repo = users_repo()
user = repo.get_by_email_ci("e2e@example.com")
if user is None:
    sys.exit("seeded admin is missing")
repo.update(id=user["id"], must_change_password=False)
PY
}

cmd="${1:-}"
case "${cmd}" in
  up)
    require_image "${2:-}"
    compose up -d --pull always --wait --wait-timeout "${READY_TIMEOUT_S}" agnes
    wait_ready
    allow_password_login
    ;;
  swap)
    require_image "${2:-}"
    compose pull migrate agnes
    compose run --rm --no-deps migrate
    compose up -d --no-deps --force-recreate --wait --wait-timeout "${READY_TIMEOUT_S}" agnes
    wait_ready
    ;;
  down)
    export AGNES_RC_IMAGE="${AGNES_RC_IMAGE:-down}"
    export AGNES_RC_POSTGRES_IMAGE="${AGNES_RC_POSTGRES_IMAGE:-down}"
    compose down --volumes --remove-orphans
    ;;
  *)
    usage
    ;;
esac
