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
  OOM-killed.** On Linux, conversion processes, LibreOffice included, are
  ranked above the extraction worker for the kernel's OOM killer, and a
  process converting a document above an idle one, so that when the container
  runs out of memory the kernel is likely to stop a conversion process rather
  than the worker. This is a preference, not a guarantee: the kernel may still
  pick a different conversion process, the worker, or the whole container. A
  document whose conversion process was stopped counts as `convert_failed`;
  when an idle conversion process is found dead before a document is sent to
  it, the document goes to a ready standby process if there is one. A LibreOffice
  process killed this way is reported as `memory_kill`, no longer as a
  document LibreOffice could not convert. After each conversion, its
  conversion process kills any processes the conversion left behind.
