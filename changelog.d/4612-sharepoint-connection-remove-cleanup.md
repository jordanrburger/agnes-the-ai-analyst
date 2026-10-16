### Fixed
- **Removing a SharePoint connection no longer leaves jobs failing every few
  minutes.** Removing the connection now deletes its document-access state
  (drives, permission sets, file bindings, site groups, site policies) and its
  crawl state, and soft-deletes the collections that no other SharePoint
  connection uses, together with the grants the permission sync created on
  them. Background SharePoint jobs whose connection is gone now end with
  `connection_removed` instead of failing or repeating, and the freshness
  dispatch drops the access and crawl state of a connection that no longer
  exists, so an instance that already has such leftovers stops failing on its
  own.
