### Fixed
- **Removing a SharePoint connection no longer leaves jobs failing every few
  minutes.** Removing the connection now deletes its document-access state
  (drives, permission sets, file bindings, site groups, site policies) and its
  crawl state and the collection grants the permission sync created. Its
  collections that hold documents stay in the Library: under the Collection
  read model the groups an admin granted them to keep reading them, under the
  Document read model only admins do. Its empty collections are deleted, and
  a collection another SharePoint connection uses is left alone. Background
  SharePoint jobs whose connection is gone now end with
  `connection_removed` instead of failing or repeating, and the freshness
  dispatch drops the access and crawl state of a connection that no longer
  exists, so an instance that already has such leftovers stops failing on its
  own.
