### Removed
- **`agnes server` (`status`/`logs`/`restart`/`deploy`/`rollback`/`backup`) is gone.**
  It was a thin `subprocess`/`shell=True` wrapper around `docker compose`
  (`deploy`/`rollback` shelled out to Kamal, unused since this project moved
  to Docker Compose + the host-side auto-upgrade/state-applier) that only
  ever worked when run directly on the server host with Docker access — the
  CLI is never installed there, and it carried no RBAC gate, no confirmation
  before `restart`, and no warning that it was local-shell-only rather than
  a remote admin operation. `agnes diagnose` and the `troubleshoot` skill
  now point at the `docker compose` commands directly instead.
