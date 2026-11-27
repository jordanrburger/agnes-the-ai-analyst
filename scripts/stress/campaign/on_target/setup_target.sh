#!/bin/sh
set -eu
HERE=$(dirname "$(readlink -f "$0")")
. "$HERE/common.sh"
REPO=${1:?usage: setup_target.sh <image-repo> <tag> <pg-max-connections> [switch-key ...]}
TAG=${2:?image tag}
PG_MAX=${3:?AGNES_PG_MAX_CONNECTIONS for all replicas together}
shift 3
OVERLAY=$HERE/replicas.yml
[ -s "$OVERLAY" ] || { echo "no $OVERLAY; generate it with replica_overlay.py" >&2; exit 1; }
cd "$APP"
if [ ! -d "$STATE/backup" ]; then
  mkdir -p "$STATE/backup"; chmod 700 "$STATE" "$STATE/backup"
  cp -p .env Caddyfile docker-compose*.yml "$STATE/backup"/
fi
set_key() {
  if grep -q "^$1=" .env; then sed -i "s|^$1=.*|$1=$2|" .env; else printf '%s=%s\n' "$1" "$2" >> .env; fi
}
docker pull -q "$REPO:$TAG"
CID=$(docker create "$REPO:$TAG")
TMP=$(mktemp -d)
docker cp "$CID:/opt/agnes-host/." "$TMP/"
docker rm "$CID" >/dev/null
cp "$TMP"/docker-compose*.yml .
cp "$TMP/Caddyfile" Caddyfile
rm -rf "$TMP"
set_key AGNES_IMAGE_REPO "$REPO"
set_key AGNES_TAG "$TAG"
set_key AGNES_COORDINATION_BACKEND redis
set_key AGNES_REDIS_URL redis://redis:6379/0
set_key AGNES_PG_MAX_CONNECTIONS "$PG_MAX"
cp "$OVERLAY" docker-compose.stress-replicas.yml
grep -q '^COMPOSE_FILE=.*docker-compose.stress-replicas.yml' .env \
  || sed -i 's|^\(COMPOSE_FILE=.*\)$|\1:docker-compose.stress-replicas.yml|' .env
grep -q '^COMPOSE_FILE=.*docker-compose.stress-replicas.yml' .env \
  || { echo "COMPOSE_FILE missing from .env; add the overlay by hand" >&2; exit 1; }
docker compose --profile standalone rm -sf app api >/dev/null 2>&1 || true
docker compose --profile tls up -d --remove-orphans
docker compose --profile tls up -d --no-deps --force-recreate caddy
if [ ! -f "$STATE/backup/instance-overlay.state" ]; then
  docker exec "$(service_container api1)" python -c '
import sys
from app.instance_overlay import overlay_path
path = overlay_path()
sys.stdout.write(path.read_text() if path.exists() else "")
' > "$STATE/backup/instance-overlay.yaml"
  docker exec "$(service_container api1)" python -c '
from app.instance_overlay import overlay_path
print("present" if overlay_path().exists() else "absent")
' > "$STATE/backup/instance-overlay.state"
fi
for feature in "$@"; do sh "$HERE/set_feature.sh" "$feature" true; done
grep -E '^(AGNES_TAG|AGNES_IMAGE_REPO|COMPOSE_FILE)=' .env
docker compose ps --format '{{.Name}} {{.Status}}'
