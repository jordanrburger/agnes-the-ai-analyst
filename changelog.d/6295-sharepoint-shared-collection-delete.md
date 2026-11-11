### Fixed
- **A SharePoint sync no longer removes another connection's copy of a file.** In document mode,
  when two connections feed one collection and a file moves into a folder only the other
  connection covers, the moving connection's sync used to delete that copy too, so the file
  went missing until it changed again or was re-crawled. A sync now removes a collection's copy
  only when it indexed that copy itself or no other connection still covers the file there. A
  file that leaves every scope is still removed from every collection, and a reconcile now also
  removes a file the connection indexed but has no change tag for.
