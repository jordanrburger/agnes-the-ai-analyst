### Added
- **Super admin mode, off by default.** With the new `super_admin` switch on
  (`access.super_admin_enabled` in `instance.yaml`, not editable from the admin
  UI) and at least one email listed under `access.super_admins`, only a super
  admin changes who is an admin or a super admin and grants the two new rights,
  Transcript access and Audit log access; an admin without them no longer reads
  other people's transcripts or the audit trail of everyone. Postgres only;
  `/api/health` reports the mode as `off`, `on`, `misconfigured` or
  `unsupported_backend`. Off: every check is today's admin check.
