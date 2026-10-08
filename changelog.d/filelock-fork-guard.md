### Fixed

- SharePoint crawl shards no longer fail at start with `os.fork is unsafe while filelock is changing descriptor ownership`. Since 3.30, `filelock` refuses a fork while any other thread of the process takes or releases a file lock, and a shard forks its document-conversion processes while other shards run in the same worker; `filelock` is held below 3.30 again.
