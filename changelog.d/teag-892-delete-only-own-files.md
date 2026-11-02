### Fixed
- **A new SharePoint file is no longer removed by a second connection that
  syncs at the same time.** When two connections write to the same collection
  and their document-mode syncs ran together, one could remove a file the
  other had just indexed. Now a connection removes only files it indexed
  itself.
