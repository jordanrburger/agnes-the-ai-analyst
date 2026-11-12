### Changed
- **An instance workflow no longer pauses during a temporary outage, and its
  failures alert the admins.** The workflow watcher reads an error code from
  the failed action: a temporary error (the upstream or the job runner is
  down, the job failed or timed out) keeps the schedule running with one alert
  to every admin's inbox and the instance alert webhook; a lasting error (a
  revoked permission, a changed job or service account) or an unknown one
  pauses the workflow at once with an alert. A second alert follows when no
  run has succeeded for `workflows.instance_freshness_minutes` (default 60),
  and the first successful run closes both. Regular workflows keep the
  three-failures pause. Behind `agent_workflows_engine`; see
  `docs/workflows.md` → *Instance workflows*.
