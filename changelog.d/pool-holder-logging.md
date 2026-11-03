### Changed
- **A database connection timeout now says what held the connections.** When a
  caller gives up waiting, the process logs at most one warning a minute per
  connection pool, listing each connection's holder by code location, age, thread
  and request id. See
  `docs/migrations.md`.
