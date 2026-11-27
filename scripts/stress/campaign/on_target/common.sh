[ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }
APP=${STRESS_TARGET_APP_DIR:?STRESS_TARGET_APP_DIR is not set}
STATE=${STRESS_TARGET_STATE_DIR:?STRESS_TARGET_STATE_DIR is not set}
ADMIN_JWT=$STATE/admin.jwt
service_container() {
  name=$(cd "$APP" && docker compose ps --format '{{.Name}}' "$1" | head -1)
  [ -n "$name" ] || { echo "no running container for service $1 in $APP" >&2; exit 1; }
  printf '%s\n' "$name"
}
pg_query() {
  pg=$(service_container postgres)
  docker exec -i "$pg" sh -c 'exec psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -XAtq "$@"' psql "$@"
}
admin_call() {
  [ -s "$ADMIN_JWT" ] || { echo "no admin token at $ADMIN_JWT; run mint_admin.sh" >&2; exit 1; }
  host=$1; method=$2; path=$3; body=${4:-}
  if [ -n "$body" ]; then
    sed 's/^/Authorization: Bearer /' "$ADMIN_JWT" | curl -sS --fail-with-body --max-time 60 -H @- -H 'Content-Type: application/json' -X "$method" -d "$body" "https://$host$path"
  else
    sed 's/^/Authorization: Bearer /' "$ADMIN_JWT" | curl -sS --fail-with-body --max-time 60 -H @- -X "$method" "https://$host$path"
  fi
}
