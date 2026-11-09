### Fixed
- **The SharePoint conversion memory guard now covers LibreOffice.**
  `extraction.crawler.convert_child_max_rss_mb` counts the LibreOffice
  process a conversion starts, not only the conversion worker itself, so a
  runaway LibreOffice conversion is stopped and that one file counts as
  `convert_failed` instead of pushing the extraction worker towards an OOM
  kill. A conversion that is stopped, recycled or crashes now also ends the
  LibreOffice processes it started; any process that outlived its conversion
  worker is logged as a warning (`killed N process(es) a conversion worker
  left behind`).
- **A large document is less likely to get the extraction worker container
  OOM-killed.** On Linux, a process converting a document, LibreOffice
  included, is now preferred over the extraction worker, and over idle
  conversion processes, when the kernel has to free memory in the container,
  so the worker and its other lanes keep running. The kernel may stop any
  converting process, not necessarily the one using the most memory; the
  document it was converting counts as `convert_failed`. When an idle
  conversion process was stopped before it received a document, the document
  goes to a ready standby process if there is one. A LibreOffice process
  killed this way is reported as `memory_kill`, no longer as a document
  LibreOffice could not convert. Processes a conversion leaves behind are
  ended before the worker takes its next document.
