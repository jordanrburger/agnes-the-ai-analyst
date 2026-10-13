### Added
- **SharePoint permission changes are applied within minutes for a library whose permissions have been read.** Every 5
  minutes the library's permission changes are read and applied and permissions older than
  `sharepoint.access.refresh_interval_hours` are re-read (a failed read is retried after 10 minutes), and a reconcile of
  missed content and unbound files runs every `sharepoint.access.reconcile_interval_hours` (default 3, new key in
  `/admin/server-config`). When Microsoft drops the
  library's change position (`410`), the known permissions are re-read at once and a permission re-walk runs in the
  background. `POST …/access/acl-refresh`, `agnes admin sharepoint access acl-refresh` and *Refresh permissions now*
  re-read the permissions on demand; the status route, the CLI status and the *Document permissions* panel show per
  library the change generations, when permissions and content were last read, and the last reconcile.
- **With the `document` read model, walked libraries get content and permission changes through one notification.**
  On the switch, the library's content is read from its own change list (one catch-up extraction covers the moment
  before), the Graph subscriptions are recreated with security notifications on, and the webhook secret moves to the
  vault. Switching back to `collection` restores the previous content path and subscriptions.

### Changed
- **A SharePoint connection on the `document` read model keeps its webhook secret in the vault.** Once moved, rotating the secret (`POST …/webhook`, `agnes admin sharepoint webhook-secret rotate`) no longer
  returns it, and `agnes admin sharepoint webhook-secret status|delete` and `GET`/`DELETE …/webhook/secret` show
  whether it is set and remove it. In the `collection` read model nothing changes for content, notifications or the
  secret.
- **The refresh and staleness check is stricter.** `sharepoint.access.refresh_interval_hours` plus 20 % jitter and the
  5-minute check must be less than `sharepoint.access.max_age_hours`.

### Fixed
- **A SharePoint membership refresh that cannot reach Microsoft now shows as failed.** The site groups and membership
  snapshots it was to read keep their last complete state and count under `last_attempt_failed` in the access status
  and the *Document permissions* panel.
