### Fixed
- **The SharePoint changes feed now shows files that the sync removed.** A file
  that a SharePoint crawl, the document-mode sync or a folder reindex removes
  from a collection now gets a `deleted` event, the same as a hand delete. Before
  this fix, those removals left no trace, so a file missing from search could
  not be traced back to the run that removed it.
