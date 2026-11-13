### Fixed
- **An admin can now change how long a folder reindex may run, and its timeout names the right setting.**
  A folder reindex (the Library's **Reindex folder** button, `agnes collections reindex-folder`) always
  stopped after 15 minutes, yet its error said `extraction.timeout_s` elapsed, which sent admins to the
  crawl's own limit that a reindex never read. The limit is now `extraction.folder_reindex_timeout_s`
  (**Folder reindex time limit** in `/admin/server-config`, default 900 seconds, 60 to 86400, read on
  every reindex), and the timeout message names it.
- **The largest file to index and the per-file conversion time are now on the Instance settings page.**
  `extraction.crawler.max_file_mb` (**Largest file to index**, default 50 MB, 0 to 10240, 0 means no limit)
  and `extraction.crawler.item_timeout_s` (**Per-file conversion time**, default 300 seconds plus 20
  seconds per MB, up to 30 minutes, 0 turns it off) were already read on every run but could only be set
  through `agnes admin config apply`. They now show under Knowledge & memory, and a save outside their
  range is refused.
