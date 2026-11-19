### Fixed
- The hourly knowledge packaging pass no longer counts or walks the chunks of a corpus whose files all
  come from SharePoint while SharePoint content is excluded from packaging. Its packaged artifact is
  empty by design, so the pass now answers that from file metadata instead of a chunk count that hit
  the database statement timeout on a very large corpus. A corpus that mixes SharePoint and other files
  is packaged as before.
