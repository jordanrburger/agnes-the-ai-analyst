### Fixed

- **A SharePoint crawl that lists a folder from scratch now removes the
  documents whose files were deleted in SharePoint.** A first crawl, an admin
  resync and the restart after an expired delta link list only what exists
  now, so a file deleted in the meantime stayed in its Collection for good
  (#3536). When such a listing completes, each target removes the documents
  it owns that the listing did not return and whose file Graph reports as
  deleted or moved out of every folder that feeds the Collection, through the
  same delete path a normal delete takes, and the run report counts them as
  `reconciled_deleted`. Nothing is removed when the listing did not
  complete, for a document written after it began, for anonymised or site
  Scopes, or when another drive feeds the same Collection. Each folder Scope
  now stores its root folder's path (`rel_root`), written by its
  connection's crawls, so this check makes no extra Graph calls. Documents
  deleted before this fix disappear at the next resync, once every
  connection feeding the Collection has crawled once.
