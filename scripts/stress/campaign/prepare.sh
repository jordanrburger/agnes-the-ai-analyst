#!/bin/bash
set -euo pipefail
source "$(dirname "$0")/env.sh"
TAG=${1:?usage: prepare.sh <image-tag> [switch-key ...]}
shift
: "${STRESS_IMAGE_REPO:?STRESS_IMAGE_REPO is not set}"
: "${STRESS_REPLICAS:?STRESS_REPLICAS is not set}"
: "${STRESS_DATA_MOUNT:?STRESS_DATA_MOUNT is not set}"
: "${STRESS_REDIS_IMAGE:?STRESS_REDIS_IMAGE is not set}"
: "${STRESS_PG_MAX_CONNECTIONS:?STRESS_PG_MAX_CONNECTIONS is not set}"
: "${STRESS_ADMIN_TOKEN_HOURS:?STRESS_ADMIN_TOKEN_HOURS is not set}"
REPO_ROOT=$(cd "$STRESS_TOOLS_DIR/../.." && pwd)
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/on_target"
python3 "$STRESS_TOOLS_DIR/replica_overlay.py" --replicas "$STRESS_REPLICAS" --data-mount "$STRESS_DATA_MOUNT" \
  --redis-image "$STRESS_REDIS_IMAGE" > "$WORK/on_target/replicas.yml"
cp "$STRESS_TOOLS_DIR"/campaign/on_target/*.sh "$STRESS_TOOLS_DIR/container_sampler.py" "$STRESS_TOOLS_DIR/caddy_log.py" "$WORK/on_target/"
python3 - "$REPO_ROOT/uv.lock" > "$WORK/requirements.txt" <<'PY'
import sys
import tomllib

wanted = {"httpx", "pyyaml", "opentelemetry-proto", "protobuf"}
packages = tomllib.load(open(sys.argv[1], "rb"))["package"]
pins = {p["name"]: p["version"] for p in packages if p["name"] in wanted}
missing = wanted - set(pins)
if missing:
    raise SystemExit(f"uv.lock has no pin for {sorted(missing)}")
print("\n".join(f"{name}=={version}" for name, version in sorted(pins.items())))
PY
cp "$STRESS_TOOLS_DIR/otlp_ingest.py" "$STRESS_TOOLS_DIR/provision.py" "$STRESS_TOOLS_DIR/concurrent_load.py" "$WORK/"
push lg "$WORK" otlp_ingest.py provision.py concurrent_load.py requirements.txt
lg "cd $REMOTE && mkdir -p runs && (python3 -c 'import ensurepip' 2>/dev/null || (sudo apt-get update -qq && sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-venv >/dev/null)) && python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt && echo generator-ready"
push tg "$WORK" on_target
target_sudo check_host.sh "$STRESS_TARGET_HOST"
target_sudo setup_target.sh "$STRESS_IMAGE_REPO" "$TAG" "$STRESS_PG_MAX_CONNECTIONS" "$@"
target_sudo mint_admin.sh "$STRESS_ADMIN_TOKEN_HOURS"
for _ in $(seq 1 30); do
  code=$(tg "curl -s -o /dev/null -w '%{http_code}' --max-time 10 https://$STRESS_TARGET_HOST/api/health" || true)
  [ "$code" = "200" ] && break
  sleep 10
done
echo "target health: ${code:-none}"
[ "${code:-}" = "200" ] || { echo "target did not answer /api/health with 200" >&2; exit 1; }
