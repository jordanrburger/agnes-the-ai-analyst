### Fixed
- **A data app deployed for the first time no longer waits for someone to open it before it shows as running.** The idle sweep now recovers a `deploying` app whose container is ready after one minute instead of ten, and finishes its deployment record as `succeeded` (or `failed` when the deploy timed out), so the latest version can be approved and rolled back. The app page also checks readiness every few seconds while the app is deploying and updates the status without a reload.

### Changed
- **The admin Tables page labels a table a data app collects as "Server only".** It showed "Synced copy" although `agnes pull` never copies such a table. The docs now describe adding an app's table to a data package.
