### Added
- **Operators can collect a redacted evidence bundle for a time window on the
  VM with one command.** `scripts/ops/agnes-incident-bundle.sh --since … --until …`
  gathers container state and restarts, docker events, app / Postgres / proxy
  logs with per-minute volume and latency tables, the host journal (OOM,
  cron, systemd units, auto-upgrade and watchdog), host resources, a
  read-only Postgres statistics and audit-log extract, and a machine summary
  with verdict hints; tokens, emails, hostnames and public IPs are redacted
  by default. Runbook: `docs/runbooks/incident-bundle.md`.

### Fixed
- **Deploying a data app no longer freezes every other request while its
  repository is scanned.** The deploy check (`git ls-tree` + `git cat-file`
  over every blob) ran synchronously inside the async deploy handler, so a
  large repository stalled the whole app for the scan's duration; it now runs
  in the thread pool.
