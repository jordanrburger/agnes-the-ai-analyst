### Added
- **Admins can see which routes use the server's CPU.** With the new
  `worker_load_metrics` switch on (off by default), every server process
  records per minute the request count, wall time and CPU time of each route,
  its event-loop lag and how long requests waited for a database connection,
  and keeps seven days. Read it with `agnes admin telemetry worker-load`,
  `GET /api/admin/telemetry/worker-load` or the `admin_telemetry_worker_load`
  tool. Off, nothing is measured or stored. Postgres only.
