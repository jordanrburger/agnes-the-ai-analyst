### Fixed

- On a SharePoint connection in document mode, a change notification for a library that has not had its first load no longer queues a crawl of the whole connection. The notification is recorded in the audit log as `unmanaged_drive` with the drive ids. A crawl of every scope to load one new library was what stalled the drives that were already in sync.
