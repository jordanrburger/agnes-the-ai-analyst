### Added
- **An admin can set up Google Workspace group sync without server access.** In
  Admin, Server config, Access, a Google card (and `agnes admin group-source google`)
  takes the admin email to impersonate, an optional group prefix and admin group,
  and a service-account key stored in the vault, so an instance off Google Cloud
  can sync groups too. Test lists a person's groups before the source is turned
  on; turning it off removes every Google group membership and the prefix
  sign-in gate stops applying. While it is on, its group prefix guards sign-in
  exactly as the environment prefix does: a person with no matching group, or
  whose groups Google cannot confirm, is refused. A person deleted from
  Workspace loses their Google groups at the next refresh. It is behind the `google_group_source`
  rollout switch, off by default: with the switch off nothing changes, and an
  instance configured by environment variables keeps working until an admin turns
  the managed source on. See `docs/auth-group-sources.md`.
