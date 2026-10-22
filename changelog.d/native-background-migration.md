### Fixed

- Allow operators to stage existing chat workspaces after switching to the native runtime on Postgres, while new chats keep running. Background imports preserve active workspaces and refuse to overwrite an already prepared or migrated conversation.
- Verify database restores against the final PostgreSQL server instead of its temporary initialization server, and retain private diagnostics when verification fails.
