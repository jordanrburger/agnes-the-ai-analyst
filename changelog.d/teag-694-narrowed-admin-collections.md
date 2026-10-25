### Fixed
- **A narrowed admin credential no longer reads other people's private
  uploads.** An admin's `surface='stack'` token (the one `agnes init` and
  `agnes login` mint, the web-chat sandbox, MCP connectors) now reaches
  collections like any analyst does: its own uploads and those shared with
  its groups. Another person's private collection is no longer listed by
  `GET /api/collections` and its detail, file list, preview and raw file
  answer 403 or 404, through the CLI and the MCP `collection_get` and
  `collection_file_read` tools as well. Uploading, moving, reingesting or
  deleting a file in such a collection, and renaming or deleting the
  collection itself, is refused the same way, the
  collections listed in the workspace prompt `agnes init` writes follow the
  same rule, and on a tiered collection reached through a group the token
  sees the tiers its groups hold. A browser session or a full-surface token
  (`agnes init --as-admin`) keeps the admin's reach.
