### Added
- **The `document` SharePoint read model now checks SharePoint permissions per document** for knowledge search,
  collection search, collection file lists and counts, previews, raw files and chat document links. A person sees a
  SharePoint document when they signed in with Microsoft, their group memberships are fresh, and the document's
  permissions (read by a permission walk) name them or one of their groups; the collection grant still applies on
  top, so a collection granted to Everyone means "SharePoint decides". A collection in which a person can read no
  document is no longer listed for them, and file counts count readable documents only. Libraries with no recent
  completed walk keep their documents hidden. `collection` mode, the default, is unchanged.
- The connection's *Document permissions* panel and `agnes admin sharepoint access status` show each library as
  ready or not ready, list scopes that were never walked, and count the documents hidden until their library is
  ready.
- The SharePoint connection wizard and the `read_model` setting warn that the `document` read model does not
  enforce restricted site access or restricted content discovery, and that a site's custom permission level without
  "Open Items" may be reported as read, so its holders may read the content; the *Document permissions* panel repeats
  the second warning next to each site that defines such a level. Confirm both with the tenant's IT before switching
  to `document`.
