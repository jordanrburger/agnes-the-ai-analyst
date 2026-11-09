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
- **A large document no longer gets the extraction worker container
  OOM-killed.** Document conversion processes, LibreOffice included, are now
  the kernel's first choice when the container runs out of memory, so the
  kernel stops the largest conversion instead of the extraction worker, and
  that file counts as `convert_failed`.
