#!/usr/bin/env bash
# Entrypoint of the demo's agnes container: tests/e2e/start.sh with the demo
# instance.yaml and the git-broker redirect (agnes_serve.py) instead of plain
# uvicorn.
set -euo pipefail
mkdir -p /data/state /data/marketplaces /data/analytics
cp /app/tests/e2e/demo/instance.yaml.demo /data/state/instance.yaml
/opt/venv/bin/python /app/tests/e2e/load-sample-data.py
cd /app
exec /opt/venv/bin/python /app/tests/e2e/demo/agnes_serve.py
