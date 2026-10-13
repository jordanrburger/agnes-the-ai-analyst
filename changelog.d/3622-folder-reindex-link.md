### Added

- **A SharePoint folder link can be pasted to reindex that folder.** Paste the
  folder's address or its **Copy link** sharing link into a SharePoint-fed
  collection's search box in the Library: the page shows that folder with the
  **Reindex folder** button, also for a brand-new folder the collection does
  not show yet. `agnes collections reindex-folder` and the
  `collection_folder_reindex` MCP tool accept the link too, so the chat agent
  can reindex a folder from a link pasted into the chat; an agent is checked
  against its own access to every collection the folder feeds.
