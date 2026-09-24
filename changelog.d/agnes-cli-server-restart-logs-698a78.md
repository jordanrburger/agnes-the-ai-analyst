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

### Fixed
- **`instance.logo_svg` / `logo_mark_svg` / `support` / `overview` /
  `custom_scripts` now require the same danger-zone confirmation as
  `auth`/`server`.** All five render raw, unescaped HTML/JS (Jinja `| safe`)
  into pages other people see — `logo_svg` and `support` reach the
  pre-auth `/login` page, live, with no restart — but `instance` was never in
  `_DANGER_SECTIONS`, so a save touching them went through with no
  confirmation and no distinct audit signal. Gated per-field rather than
  section-wide (a new `_DANGER_FIELDS` in `app/api/admin.py`,
  `--confirm-danger` in `agnes admin config apply`, a confirmation dialog in
  `/admin/server-config`) so a routine edit to `instance.name`/`subtitle`/
  `theme` is unaffected. The gate fires only on an actual change to a
  non-empty value — the editor resends every leaf of the section it's
  saving, so a bare presence or inequality check would have flagged every
  future save of an instance that has ever set a custom logo.
