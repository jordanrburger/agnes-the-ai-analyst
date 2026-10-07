### Changed
- **`POST /api/data-apps/{slug}/deploy` no longer reports `running` the moment
  the container is started.** It now waits (up to `data_apps.deploy_wait_seconds`,
  default 30, editable in `/admin/server-config`; 0 = do not wait) for the
  container's own health check and answers `200 running` when the app serves,
  `202 deploying` when it is still starting (poll `GET .../readiness`), or
  `502 app_failed_to_start` with the app in `error` when the container exited
  during the wait. `agnes app deploy` accepts the 202 and gains `--wait`, which
  blocks until the app serves and exits non-zero if it never does; the
  `data_app_deploy` MCP tool returns the same `state`/`ready` fields.
- **Data app responses carry a `state_label` in plain words**: an app that is
  never deployed reads `not deployed` (stored state `created`); `running` is
  shown only once the container is healthy, including after a data-identity
  redeploy. `agnes app
  list|show|deploy` print the label; the stored `state` values are unchanged.
