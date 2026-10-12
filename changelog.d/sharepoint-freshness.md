### Added
- **SharePoint permission and content changes are applied within minutes for a library whose permissions have been read.**
  A change notification (now including permission changes) starts a read of the library's changes, a 5-minute check is the
  backstop for a lost notification, and a full reconcile runs every `sharepoint.access.reconcile_interval_hours`
  (default 3, new key in `/admin/server-config`). When Microsoft drops the library's change position (`410`), the known
  permissions are re-read at once and a permission re-walk runs in the background. `POST …/access/acl-refresh`,
  `agnes admin sharepoint access acl-refresh` and *Refresh permissions now* re-read the permissions on demand; the
  status route, the CLI status and the *Document permissions* panel show per library the change generations, when
  permissions and content were last read, and the last reconcile. An instance Microsoft cannot reach runs on the
  backstop and the reconcile alone.

### Changed
- **A walked SharePoint connection keeps its webhook secret in the vault and gets security notifications.** After a
  connection's first walk, rotating the secret (`POST …/webhook`, `agnes admin sharepoint webhook-secret rotate`) no longer
  returns it, and `agnes admin sharepoint webhook-secret status|delete` and `GET`/`DELETE …/webhook/secret` show
  whether it is set and remove it. Its Graph subscriptions are recreated once with security notifications on. A
  notification for a walked library no longer starts a full corpus extraction; other libraries behave as before.
- **The refresh and staleness check is stricter.** `sharepoint.access.refresh_interval_hours` plus 20 % jitter must be less
  than `sharepoint.access.max_age_hours`.
