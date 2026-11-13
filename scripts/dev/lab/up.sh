#!/usr/bin/env bash
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../../.." && pwd)"
NAME=agnes-lab
MAIN="$(cd "$ROOT" && cd "$(git rev-parse --path-format=absolute --git-common-dir)/.." && pwd -P)"
ENV_FILE="$HERE/.env.lab"

if ! command -v limactl >/dev/null 2>&1; then
  echo "limactl not found: brew install lima" >&2
  exit 1
fi

STATUS="$(limactl list --format '{{.Status}}' "$NAME" 2>/dev/null || true)"
case "$STATUS" in
  Running) ;;
  Stopped) limactl start "$NAME" --tty=false ;;
  *) limactl start --name "$NAME" "$HERE/agnes-lab.yaml" --mount "$MAIN:w" --tty=false ;;
esac

limactl shell --workdir "$ROOT" "$NAME" -- bash "$ROOT/scripts/dev/lab/provision-host.sh"

if [ ! -f "$ENV_FILE" ]; then
  umask 077
  {
    echo "APPS_RUNNER_TOKEN=$(openssl rand -hex 32)"
    echo "POSTGRES_PASSWORD=$(openssl rand -hex 16)"
    echo "CHAT_SANDBOX_IMAGE_PREFIX=agnes-chat-sandbox"
  } > "$ENV_FILE"
fi

if ! grep -q '^INCUS_GID=' "$ENV_FILE"; then
  echo "INCUS_GID=$(limactl shell "$NAME" -- getent group incus-admin | cut -d: -f3)" >> "$ENV_FILE"
fi
if ! grep -q '^DOCKER_GID=' "$ENV_FILE"; then
  echo "DOCKER_GID=$(limactl shell "$NAME" -- stat -c %g /var/run/docker.sock)" >> "$ENV_FILE"
fi
if ! grep -q '^COMPUTERS_HOST_DATA_DIR=' "$ENV_FILE"; then
  echo "COMPUTERS_HOST_DATA_DIR=$(limactl shell "$NAME" -- sudo docker volume inspect agnes-lab_data --format '{{.Mountpoint}}' 2>/dev/null || echo /var/lib/docker/volumes/agnes-lab_data/_data)" >> "$ENV_FILE"
fi

[ -f "$ROOT/.env" ] || touch "$ROOT/.env"

limactl shell --workdir "$ROOT" "$NAME" -- sg docker -c "bash -euo pipefail -c '
  docker build -t agnes-chat-sandbox:latest app/initial_workspace_default/docker-sandbox
  docker compose -p agnes-lab --env-file scripts/dev/lab/.env.lab \
    -f docker-compose.yml -f docker-compose.postgres.yml \
    -f docker-compose.local-dev.yml -f docker-compose.lab.yml \
    --profile apps --profile computers up -d --build
'"

for _ in $(seq 1 90); do
  if curl -fs http://localhost:8000/api/health >/dev/null; then
    echo "Agnes is up at http://localhost:8000"
    exit 0
  fi
  sleep 5
done
echo "Agnes did not answer on http://localhost:8000/api/health" >&2
exit 1
