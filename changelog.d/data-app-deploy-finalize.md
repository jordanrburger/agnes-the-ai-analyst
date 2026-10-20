### Fixed
- **A data app deployed for the first time no longer waits for someone to open it before it shows as running.** The idle sweep now recovers a `deploying` app whose container is ready after one minute instead of ten, and finishes its deployment record as `succeeded` (or `failed` when the deploy timed out), so the latest version can be approved and rolled back. The app page also checks readiness every few seconds while the app is deploying and updates the status without a reload.

### Changed
- **The admin Tables page labels a table a data app collects as "Server only".** It showed "Synced copy" although `agnes pull` never copies such a table. The docs now describe adding an app's table to a data package.
- **A collaborator can no longer change the data packages an app that reads the owner's data is built on.** Changing the declared packages, by `PATCH` or in `agnes-config/tables.json` at deploy, is refused for a collaborator with `collaborator_cannot_change_data_packages` while the app's data identity is `owner`; a deploy still applies its tables and reports `data_packages_refused`. In viewer mode and on a linked app a collaborator may still change them.
- **A linked app's collaborators must be able to build apps.** Adding a person or group without the app-authoring capability as a collaborator on a linked app is refused with `collaborator_needs_authoring`; opening a linked app and being given access to it still need no capability. The apps list calls a linked app "External link".

### Added
- **An app's repeated queries are answered faster.** A query an app runs again for the same reader while the tables it reads are unchanged is answered from the earlier result, and identical queries running at the same time share one run. Results are kept per reader and dropped when a table changes; live queries are only shared while running. Admins set the lifetime in `/admin/server-config` as `data_apps.query_cache_seconds` (default 60, 0 turns it off).
