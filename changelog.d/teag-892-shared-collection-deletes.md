### Fixed
- **A SharePoint file no longer disappears from search when two connections
  write to the same collection.** The document-mode sync of one connection
  removed files that another connection had indexed in the same collection,
  because they were outside its own folders. These files then never came
  back. Now a connection removes a file only when no other connection of the
  collection still tracks it, and a file the sync skips as unchanged is indexed
  again if the collection is missing it.
