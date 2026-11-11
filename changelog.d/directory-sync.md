### Added
- **Directory sync.** On an instance whose Group Source reads groups from
  Microsoft Entra, Okta or Google Workspace, each signed-in person's name, manager,
  title and unit are read from the same provider into the Directory, filling
  only what an admin edit or an import leaves empty. Admin → Directory shows a
  card per provider with its last read, its counts and the permission to grant
  when the provider refuses, with **Sync now**; `GET /api/admin/directory/sync`,
  `POST /api/admin/directory/sync/run`, `agnes admin directory sync status|run`,
  MCP `admin_directory_sync_status` and `admin_directory_sync_run`. Behind the
  new `directory_sync` rollout switch, which needs `directory`; Postgres only.
  Guide: [Admin guide: the directory](/documentation/admin-directory).
