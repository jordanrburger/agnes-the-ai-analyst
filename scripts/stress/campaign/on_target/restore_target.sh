#!/bin/sh
set -eu
HERE=$(dirname "$(readlink -f "$0")")
. "$HERE/common.sh"
[ -d "$STATE/backup" ] || { echo "no backup in $STATE/backup" >&2; exit 1; }
cd "$APP"
docker compose --profile tls down --remove-orphans
rm -f docker-compose.stress-replicas.yml
cp -p "$STATE/backup"/.env "$STATE/backup"/Caddyfile "$STATE/backup"/docker-compose*.yml .
docker compose --profile tls up -d
rm -f "$ADMIN_JWT"
