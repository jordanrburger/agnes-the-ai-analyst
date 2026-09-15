### Fixed
- **The apps-runner sidecar's own log lines now reach `docker logs`.** The
  process called `uvicorn.run` with no logging configured, and uvicorn
  configures its `uvicorn*` loggers only — so the root logger kept its bare
  default and every INFO line the sidecar writes was dropped, the kai-sandbox
  gateway's whole create/pause/reap trail included. It now runs Agnes's shared
  `setup_logging` (same JSON shape, same `LOG_LEVEL`, `DEBUG` for the rich
  handler) and keeps its access log at the configured level rather than the
  app's WARNING floor, since it has no request-id logs or metrics to answer the
  same question.
- **The kai-sandbox gateway's documented knobs are reachable again.**
  apps-runner has no `env_file`, so it sees only what `docker-compose.yml`
  names in its `environment:` block — and the whole `KAI_SANDBOX_*` family
  beyond the key, image, network and the two ceilings was never listed:
  `KAI_SANDBOX_PIDS_LIMIT`, `_STATE_DIR`, `_DEFAULT_TIMEOUT_S`,
  `_PAUSED_MAX_AGE_S`, `_READY_TIMEOUT_S`, `_PROXY_READY_TIMEOUT_S` did
  nothing when set in `.env`, two of them while being documented as knobs. The
  reachability guard that was supposed to catch this matched `APPS_RUNNER_*`
  by prefix; it now scans by shape.
