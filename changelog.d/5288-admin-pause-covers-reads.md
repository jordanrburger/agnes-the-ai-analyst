### Added
- **Pausing admin mode can now pause the admin bypass of table access policies.** With the
  `admin_pause_covers_reads` switch on (`features.admin_pause_covers_reads`, off by
  default), an admin whose admin mode is paused on their profile, or by the instance default
  `access.admin_default_elevation: paused`, is filtered by every access policy exactly like an
  analyst for as long as the pause lasts, on queries, dry runs, previews, snapshots, schemas and
  `GET /api/me/effective-access`, the same way a `surface='stack'` token already is; the same
  pause also drops the full-surface admin reading of the usage tables and hidden data packages.
  Commands and tokens without the pause cookie and background jobs
  stay elevated, and the admin policy preview endpoints stay unfiltered. See [`table-access-policies.md`](docs/table-access-policies.md#the-admin-bypass).

### Fixed
- **A narrowed admin token no longer reads an admin session's cached unfiltered preview.** The
  response caches behind `GET /api/v2/sample` and `GET /api/v2/schema` keyed a policied table on the
  caller's identity alone, so for up to an hour a `surface='stack'` token of an admin was served the
  unfiltered rows or schema their full-surface browser session had just read. The key now also
  carries whether the admin bypass applied, with or without the new switch.

