### Added
- **Any LangChain document loader can be a document source.** `LangChainSource` wraps a loader's `lazy_load()` as a
  `DocumentSource`, so what the loader returns is chunked, embedded and searchable like any other source, and a document the
  loader stops returning is removed. It reads the whole source on every run, and refuses to remove most of a Collection's
  synced documents in one run unless `allow_mass_delete` is set. See `docs/document-sources.md`.
- **An admin can connect a Google Drive folder to a Collection.** Add a Google Drive connection with the folder's id, the
  Collection and a service account key; the Google Docs in the folder (and its sub-folders, if chosen) are synced as text
  every 6 hours by default, or on the connection's own schedule (at least 15 minutes apart). It needs the `gdrive` extra
  (`agnes[gdrive]`) on the server. See [Admin guide: Google Drive](/documentation/admin-google-drive).
- **Add, test, sync and inspect a Google Drive connection from Admin > Sources.** **Add source > Google Drive** takes the
  folder's link, a service account key, the Collection and a schedule, tests that the folder is readable (naming the
  account to share it with) and starts the first sync. The connection's details show the folder, Collection, schedule, last
  result and last error, with **Sync now**, **Edit** and a confirmed way to let a stopped sync remove documents that left
  the folder. See [Admin guide: Google Drive](/documentation/admin-google-drive).
