### Added
- **Admins can restart the scheduler, the worker, the API or the gateway
  without host access.** A new **Restart processes** card on
  `/admin/server-config`, `agnes admin process restart <target> [--lane]` and
  `POST /api/admin/processes/restart` record a restart request; each addressed
  process sees it within about ten seconds (the scheduler within one tick),
  shuts down the way `docker stop` would (in-flight requests finish, the
  worker drains for up to 45 s, a hard exit follows after 60 s by default) and
  its container's restart policy starts it again. The API process gains no
  Docker or host privilege. A process that is not its container's main process
  declines and says so. `lane` narrows a worker restart, e.g. to the
  `extraction` lane a hung crawl holds. One request per target per two
  minutes; admin-only; audited as `process.restart.request` /
  `process.restart.ack`; Postgres app-state only (typed `501` on DuckDB).
  History: `agnes admin process restarts`, `GET /api/admin/processes/restarts`.
  Design: `docs/superpowers/specs/2026-09-29-admin-process-restart-design.md`.
- **A server-config save that needs a restart now offers the button.** The
  save response carries `restart_targets` (the processes the `restart`
  sections need bounced), and `/admin/server-config` shows **Restart scheduler
  now** (or **Restart the app now** on a single-process instance) next to the
  confirmation.

### Internal
- New Postgres-only table `process_restart_requests` (Alembic
  `0174_process_restart_requests`).
