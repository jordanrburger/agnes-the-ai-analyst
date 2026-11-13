### Fixed
- **An admin can now change how long a folder reindex may run, and its timeout names the right setting.**
  A folder reindex (the Library's **Reindex folder** button, `agnes collections reindex-folder`) always
  stopped after 15 minutes, yet its error said `extraction.timeout_s` elapsed, which sent admins to the
  crawl's own limit that a reindex never read. The limit is now `extraction.folder_reindex_timeout_s`
  (**Folder reindex time limit** in `/admin/server-config`, default 900 seconds, 60 to 86400, read on
  every reindex), and the timeout message names it.
