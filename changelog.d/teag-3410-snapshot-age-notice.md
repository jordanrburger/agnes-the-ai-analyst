### Changed
- **A local `agnes query` that reads a local snapshot now says so.** For each snapshot the query reads it prints
  one `[snapshot]` line on stderr with the snapshot's fetch date and age, and that `agnes query --remote` reads the
  server table; the result on stdout is unchanged. The MCP `query` and `query_local` tools return the same line in
  `note`. `agnes snapshot create <table>` of a `server_only` table without `--ttl` now expires after 24 hours
  (`--ttl none` keeps it).
