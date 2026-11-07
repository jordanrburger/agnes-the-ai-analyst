### Fixed
- **A SharePoint crawl converting a large spreadsheet no longer gets the
  whole extraction worker OOM-killed.** The conversion memory guard
  (`extraction.crawler.convert_child_max_rss_mb`) now counts the LibreOffice
  process a conversion starts, not only the conversion worker itself, so a
  runaway LibreOffice conversion is stopped and that one file counts as
  `convert_failed`. A conversion stopped for its timeout or its memory guard
  now also ends the LibreOffice process it started, instead of leaving it
  running and holding memory.
