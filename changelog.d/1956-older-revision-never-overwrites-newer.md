### Fixed

- A SharePoint document is now written under a per-document lock, and a revision older than the one already stored is skipped. Before, a slow crawl that still held an older download could overwrite a newer revision that the content delta had stored in the meantime, and the document stayed stale until its next edit. The stored last-modified time can no longer move backwards either.
