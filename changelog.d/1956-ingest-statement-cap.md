### Fixed

- A SharePoint crawl no longer fails to index a large document with `canceling statement due to statement timeout`. The per-item database bound (`extraction.crawler.item_timeout_s`) was a deadline for the whole ingest of the document, so the time spent embedding thousands of chunks left the insert with no time at all. It is now a cap on each statement, as documented.
