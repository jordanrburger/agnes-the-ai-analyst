### Added
- **Admins can cancel a queued or running data sync.** The Sync page shows a
  Cancel sync action while a sync is live, and `agnes admin sync-cancel` and
  `POST /api/sync/cancel` do the same. A running Keboola extractor is stopped
  within about two minutes with the default settings and its temporary database,
  download folders and half-written table files are removed; a table
  the run had not reached keeps the data of its last finished sync, except on
  an instance with several Keboola connections, where a cancelled full sync
  can leave the later connections' tables out until the next sync. The
  scheduler starts a new sync on every tick (every 15 minutes by default), so
  set a table's schedule to manual to keep it from syncing again. Behind the `data_sync_cancel` switch, off by default; turn it
  on in the admin server config.
