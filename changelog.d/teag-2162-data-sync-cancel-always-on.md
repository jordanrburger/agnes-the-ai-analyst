### Removed
- **Cancelling a data sync no longer needs a setting.** Admins can always cancel
  a queued or running data sync from [Sync](/admin/sync), with
  `agnes admin sync-cancel` or `POST /api/sync/cancel`; the
  `features.data_sync_cancel` switch is gone. A value left in an instance's
  settings is ignored and hidden from `agnes admin config export`;
  `agnes admin config apply` skips it with a note, and an API save that sets it
  is refused. Send `null` to remove a leftover value. `GET
  /api/sync/status` no longer returns `cancel_enabled`.
