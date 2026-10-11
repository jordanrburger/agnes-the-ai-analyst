### Added
- **Operators can collect a redacted evidence bundle for a time window on the
  VM with one command.** `scripts/ops/agnes-incident-bundle.sh --since … --until …`
  gathers container state and restarts, docker events, app / Postgres / proxy
  logs with per-minute volume and latency tables, the host journal (OOM,
  cron, systemd units, auto-upgrade and watchdog), host resources, a
  read-only Postgres statistics and audit-log extract, and a machine summary
  with verdict hints; tokens, emails, hostnames and public IPs are redacted
  by default. Runbook: `docs/runbooks/incident-bundle.md`.
