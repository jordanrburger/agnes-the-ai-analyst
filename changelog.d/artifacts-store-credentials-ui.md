### Added
- Admins can set, rotate and clear the Artifacts object-store access keys in a new **Object store credentials** card on `/admin/server-config`, which also shows the active credential source and the latest store probe (endpoint, bucket, error). The keys are write-only and take effect without a restart.
- The store-credentials card shows "Store not configured" (with the key form still available), readable probe failures with their error type, and the probe's own check time.
