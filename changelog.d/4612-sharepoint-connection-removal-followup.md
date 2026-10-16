### Fixed
- **Removing a SharePoint connection clears document read decisions at once
  and can be retried safely.** Readers no longer keep the removed connection's
  permission data for up to a minute, and the permission-sync grants on its
  collections are deleted before the collections are, so a removal that fails
  halfway leaves nothing behind when it is run again.
