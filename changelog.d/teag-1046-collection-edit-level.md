### Changed
- **BREAKING** A group that a collection is shared with can now only read its files unless it is given
  the Editor level. Readers list, open, search, preview and download files and can still reindex a
  SharePoint folder; uploading, replacing a file in place, moving, deleting and re-ingesting need
  Editor. Owners and admins keep both. Every grant that existed before this release becomes a
  Reader, so a team whose members upload into a shared collection needs its owner to pick **Editor**
  next to the group in the Share dialog, or an admin to run
  `agnes admin grant create <group> collection <collection id> --level edit`. A refused write answers
  `403` with `reason: collection_edit_required`. The level is shown by `agnes admin grant list`, the
  admin grants API (`access_level`) and the sharing API (`levels`). Postgres only: on the DuckDB
  app-state backend every grant stays a Reader and asking for Editor answers `501`. See
  `docs/RBAC.md` → *Collection access levels*.
