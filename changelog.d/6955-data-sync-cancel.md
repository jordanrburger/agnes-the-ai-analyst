### Added
- **Admins can cancel a queued or running data sync.** The Sync page shows a
  Cancel sync action while a sync is live, and `agnes admin sync-cancel` and
  `POST /api/sync/cancel` do the same. A running Keboola extractor is stopped
  within about two minutes, the tables keep the data of their last finished
  sync, and the run's temporary files are removed. The scheduler starts a new
  sync every 15 minutes, so set a table's schedule to manual to keep it from
  syncing again. Behind the `data_sync_cancel` switch, off by default; turn it
  on in the admin server config.
