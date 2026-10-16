### Internal
- The `frontend-gates` CI job runs as two parallel Playwright shards, so the advisory gates finish well inside their timeout instead of hitting it. Artifacts are named per shard (`frontend-gates-pixel-report-<shard>`, `frontend-gates-output-<shard>`).
