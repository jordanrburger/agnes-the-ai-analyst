### Changed
- `/admin/datasource-credentials` (Instance secrets) now runs on the React app. The Google Drive, Gmail & Calendar and BigQuery sections save, test and clear exactly as before; Clear is offered only when a value is stored in the vault, and a secret field can be revealed while typing.

### Removed
- The server-rendered version of `/admin/datasource-credentials` is gone; `/_legacy/admin/datasource-credentials` no longer exists.
