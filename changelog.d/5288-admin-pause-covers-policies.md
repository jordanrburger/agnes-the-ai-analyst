### Added
- **Pausing admin mode can now pause the admin bypass of table access policies.** With the
  `admin_pause_covers_policies` switch on (`features.admin_pause_covers_policies`, off by
  default), an admin whose admin mode is paused on their profile, or by the instance default
  `access.admin_default_elevation: paused`, is filtered by every access policy exactly like an
  analyst for as long as the pause lasts, on queries, dry runs, previews, snapshots, schemas and
  `GET /api/me/effective-access`, the same way a `surface='stack'` token already is; the same
  pause also drops the full-surface admin reading of the usage tables, hidden data packages and
  other people's collections. Commands and tokens without the pause cookie and background jobs
  stay elevated, which tables the admin sees at all does not change, and the admin policy
  preview endpoints stay unfiltered. See [`table-access-policies.md`](docs/table-access-policies.md#the-admin-bypass).
