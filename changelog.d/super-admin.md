### Added
- **Super admin mode splits the Admin role in two, off by default.** With the
  new `super_admin` switch on (`access.super_admin_enabled` in `instance.yaml`,
  not editable from Instance settings) and at least one email listed under
  `access.super_admins`, only a super admin decides who is an admin or a super
  admin, changes Instance settings, sign-in settings and system secrets, runs
  scripts and registers command-line MCP sources, and manages protected
  accounts. The Admin group is then shown as Content admin. Reading other
  people's conversations (Transcript access) and the audit log of everyone
  (Audit log access) become two rights that only a super admin grants, to any
  group, admin or not; a Content admin without them keeps the usage figures
  (sessions, tokens, cost, tools, adoption). Reset and invite links are emailed
  to the person instead of shown to a Content admin. Postgres only;
  `/api/health` reports `super_admin` as `off`, `on`, `misconfigured` or
  `unsupported_backend`. Off, every check is today's admin check; the only
  differences are the reserved group name "Super Admin", the added fields
  `display_name` (groups), `is_super_admin` (`GET /api/me`) and `super_admin`
  (`GET /api/health`), and that an email already listed under
  `access.super_admins` can be invited, reset or relinked only by an admin
  whose own email is listed. Read [`docs/RBAC.md`](docs/RBAC.md#super-admin-mode) for
  what changes and the accepted gaps, and turn it on only after the operator
  checklist there.

### Fixed
- **MCP sources can no longer send a server secret to a host the admin
  chooses.** An `http` or `sse` source whose `auth_secret_env` names a variable
  outside the data-source allowlist is refused with `422` on create, on
  `preview-introspect` and on an update that repoints the URL or changes the
  field, whether or not super admin mode is on. Store the credential in the
  vault, or have the operator list the name in `AGNES_CONFIG_SECRET_ENVS`
  (which replaces the default config-only names, so list those still needed too).
- **`agnes admin activity` and `agnes admin sessions` print the server's reason
  for a 403** (for example `audit_log_access_required`) instead of
  "authentication required".
