### Added
- **Synced groups, behind the `synced_row_rules` switch (off by default).** A
  service account with the right to manage its own groups can create, fill and
  delete groups named `svc:<account id>:<name>` through `/api/sync/groups`, so
  row rules can match people kept in another system. No other account can touch
  them, every write carries the time the source was read and an older one is
  refused, and members are matched through linked identities, never service
  accounts. Admins see these groups as **Synced by a service account**,
  read-only. Nobody else can create or rename a group into that form. Deleting
  a service account that keeps such groups asks for confirmation first
  (`agnes admin remove-user --force`).
