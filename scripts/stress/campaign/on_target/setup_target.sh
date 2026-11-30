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
B=$STATE/backup
cd "$APP"
APP_REAL=$(pwd -P)
for f in .env Caddyfile docker-compose*.yml; do
  [ ! -L "$f" ] || { echo "$APP/$f is a symlink; the campaign setup only handles regular files" >&2; exit 1; }
done
if [ ! -e "$STATE" ]; then
  mkdir -p "$(dirname "$STATE")"
  mkdir -m 700 "$STATE"
fi
[ "$(stat -c '%u %a' "$STATE")" = "0 700" ] || { echo "$STATE must be a root-owned directory with mode 700; use a dedicated directory" >&2; exit 1; }
if [ -e "$B" ] && [ ! -f "$B/complete" ]; then
  echo "$B exists but is not a complete campaign backup; move it away first" >&2; exit 1
fi
if [ -f "$B/complete" ] && [ "$(cat "$B/app-dir" 2>/dev/null)" != "$APP_REAL" ]; then
  echo "$B belongs to another compose directory; use a separate state directory" >&2; exit 1
fi
if [ -e "$B.partial" ]; then
  echo "$B.partial is left from an interrupted setup; inspect and remove it first" >&2; exit 1
fi
if [ ! -f "$B/complete" ]; then
  mkdir "$B.partial"
  cp -p .env Caddyfile docker-compose*.yml "$B.partial"/
  for f in .env Caddyfile docker-compose*.yml; do echo "$f"; done > "$B.partial/files.txt"
  COMPOSE_FILE_LIST=$(sed -n 's/^COMPOSE_FILE=//p' .env | tail -1 | tr -d "\"'" | tr ':' ' ')
  [ -n "$COMPOSE_FILE_LIST" ] || { echo "$APP/.env has no COMPOSE_FILE; the campaign needs an explicit list" >&2; exit 1; }
  for f in $COMPOSE_FILE_LIST; do
    [ -f "$B.partial/$f" ] || { echo "COMPOSE_FILE names $f, which is not in the backup" >&2; exit 1; }
  done
  docker exec "$(service_container app)" python -c '
import json, sys
from app.instance_overlay import overlay_path
path = overlay_path()
json.dump({"state": "present" if path.exists() else "absent", "text": path.read_text() if path.exists() else ""}, sys.stdout)
' > "$B.partial/instance-overlay.json"
  python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); assert d["state"] in ("present", "absent") and isinstance(d["text"], str)' "$B.partial/instance-overlay.json"
  echo instance-overlay.json >> "$B.partial/files.txt"
  printf '%s\n' "$APP_REAL" > "$B.partial/app-dir"
  touch "$B.partial/complete"
  mv "$B.partial" "$B"
fi
PRE=$(mktemp -d "$APP_REAL/.stress-pre.XXXXXX")
cp -p .env Caddyfile docker-compose*.yml "$PRE"/
roll_back() {
  if [ -f "$PRE.created" ]; then
    while read -r f; do if [ -n "$f" ]; then rm -f "./$f"; fi; done < "$PRE.created"
  fi
  rm -f "$PRE.created" "$PRE.manifest"
  for f in "$PRE"/.env "$PRE"/Caddyfile "$PRE"/docker-compose*.yml; do mv -f "$f" .; done
  rmdir "$PRE" 2>/dev/null || true
  echo "setup failed before any container changed; the files from before this setup are back" >&2
}
trap 'roll_back' EXIT
set_key() {
  if grep -q "^$1=" .env; then sed -i "s|^$1=.*|$1=$2|" .env; else printf '%s=%s\n' "$1" "$2" >> .env; fi
}
docker pull -q "$REPO:$TAG"
CID=$(docker create "$REPO:$TAG")
TMP=$(mktemp -d)
docker cp "$CID:/opt/agnes-host/." "$TMP/"
docker rm "$CID" >/dev/null
touch "$B/installed-files.txt" "$PRE.created" "$PRE.manifest"
for f in "$TMP"/docker-compose*.yml docker-compose.stress-replicas.yml; do
  name=$(basename "$f")
  [ -e "$name" ] || echo "$name" >> "$PRE.created"
  [ -e "$B/$name" ] || grep -qx "$name" "$B/installed-files.txt" || echo "$name" >> "$PRE.manifest"
done
cp "$TMP"/docker-compose*.yml .
cp "$TMP/Caddyfile" Caddyfile
rm -rf "$TMP"
set_key AGNES_IMAGE_REPO "$REPO"
set_key AGNES_TAG "$TAG"
set_key AGNES_COORDINATION_BACKEND redis
set_key AGNES_REDIS_URL redis://redis:6379/0
set_key AGNES_PG_MAX_CONNECTIONS "$PG_MAX"
cp "$OVERLAY" docker-compose.stress-replicas.yml
python3 - .env <<'PY_ENV'
import sys
path = sys.argv[1]
lines = open(path).read().splitlines()
index = max(i for i, line in enumerate(lines) if line.startswith("COMPOSE_FILE="))
value = lines[index].split("=", 1)[1].strip()
quote = value[0] if value[:1] in ("'", '"') and value[-1:] == value[:1] else ""
files = [f for f in value.strip("'\"").split(":") if f]
if "docker-compose.stress-replicas.yml" not in files:
    files.append("docker-compose.stress-replicas.yml")
lines[index] = f"COMPOSE_FILE={quote}{':'.join(files)}{quote}"
open(path, "w").write("\n".join(lines) + "\n")
PY_ENV
docker compose --profile tls config --services | grep -qx api1 \
  || { echo "the effective compose set does not include the replica overlay" >&2; exit 1; }
docker compose --profile tls config -q || { echo "the campaign compose configuration does not validate" >&2; exit 1; }
docker compose --profile tls pull -q --ignore-buildable
trap - EXIT
sort -u "$PRE.manifest" >> "$B/installed-files.txt"
rm -rf "$PRE" "$PRE.created" "$PRE.manifest"
STANDALONE=$(docker ps -aq --filter "label=com.docker.compose.project.working_dir=$APP" --filter label=com.docker.compose.service=app)
if [ -n "$STANDALONE" ]; then
  echo "$STANDALONE" | xargs docker stop -t 90 >/dev/null
  echo "$STANDALONE" | xargs docker rm >/dev/null
fi
docker compose --profile tls up -d --remove-orphans
docker compose --profile tls up -d --no-deps --force-recreate caddy
[ -z "$(docker ps -q --filter "label=com.docker.compose.project.working_dir=$APP" --filter label=com.docker.compose.service=app)" ] \
  || { echo "the standalone app container is still running" >&2; exit 1; }
ACTUAL=$(pg_query -c 'show max_connections')
[ "$ACTUAL" -ge "$PG_MAX" ] || { echo "Postgres max_connections is $ACTUAL, below the requested $PG_MAX; this Postgres overlay does not read AGNES_PG_MAX_CONNECTIONS" >&2; exit 1; }
for feature in "$@"; do sh "$HERE/set_feature.sh" "$feature" true; done
grep -E '^(AGNES_TAG|AGNES_IMAGE_REPO|COMPOSE_FILE)=' .env
docker compose ps --format '{{.Name}} {{.Status}}'
