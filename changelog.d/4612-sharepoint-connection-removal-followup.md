### Fixed
- **Removing a SharePoint connection clears document read decisions at once
  and can be retried safely.** Readers no longer keep the removed connection's
  permission data for up to a minute, and running a removal again after it
  failed halfway also deletes the permission-sync grants on collections it had
  already deleted.
