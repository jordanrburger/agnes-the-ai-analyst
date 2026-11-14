### Added
- **Directory sync.** On an instance whose Group Source reads groups from
  Microsoft Entra, Okta or Google Workspace, each signed-in person's name, manager,
  title and unit are read from the same provider into the Directory, filling
  only what an admin edit or an import leaves empty. Admin → Directory shows a
  card per provider with its last read, its counts and the permission to grant
  when the provider refuses, with **Sync now**; `GET /api/admin/directory/sync`,
  `POST /api/admin/directory/sync/run`, `agnes admin directory sync status|run`,
  MCP `admin_directory_sync_status` and `admin_directory_sync_run`. Behind the
  `people` rollout switch plus the instance setting `directory.sync.enabled`,
  which has no effect until a later release locks it open; until then the routes
  answer `409 directory_sync_off`. Postgres only.
  Guide: [Admin guide: the directory](/documentation/admin-directory).
