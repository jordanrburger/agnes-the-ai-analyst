### Added

- **Any reader of a SharePoint-fed collection can now reindex one folder.**
  Search the collection in the Library for a folder path it shows: a
  **Reindex folder** button appears with **Files up to date as of**, the start
  of the latest sync or reindex that covered the folder. The reindex runs
  apart from the connection's background sync, so it works while that sync is
  queued or stuck: new and changed files in the folder are indexed and files
  deleted from it are removed. A folder of more than 5,000 files is started
  only after the person confirms it. Also
  `agnes collections reindex-folder <collection> <folder> [--wait] [--yes]`
  and the MCP tool `collection_folder_reindex`, which has the agent ask the
  user before it starts a large folder.
  It runs on two worker slots that every process serving the `extraction`
  lane starts by itself, so no deployment change is needed.
