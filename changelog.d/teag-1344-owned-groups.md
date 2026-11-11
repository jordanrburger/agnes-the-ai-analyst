### Added
- **Owned groups, behind the `owned_groups` switch (off by default).** A group
  can have an owner, set when it is created: an admin (`owned: true`,
  `agnes admin group create --owned`) or a service app job with the new job
  right **Manage its own groups** (`write:own-groups`, through
  `/api/own-groups`). Only the owner changes its members, name or deletes it;
  another admin must confirm first (a dialog in the web, `--force` in the CLI,
  `confirm_owned=true` in the API), and the Google, Entra, Okta, SharePoint and
  Keboola group syncs never adopt or write it. A new job right **Find users**
  (`read:user-lookup`, `POST /api/users/lookup`) finds the user ids of active
  people by exact id, email or linked identity. Deleting an account that owns
  groups asks for confirmation first and deletes them with it.

### Changed
- **The job right `write:sync-groups` is now `write:own-groups`**, and
  `/api/sync/groups` is replaced by `/api/own-groups`. Existing job rights are
  renamed by the migration.
