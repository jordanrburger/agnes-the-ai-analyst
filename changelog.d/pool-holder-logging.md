### Changed
- **A database connection timeout now says what held the connections.** When a
  caller gives up waiting, the process logs one warning a minute at most, listing
  each connection's holder by code location, age, thread and request id. See
  `docs/migrations.md`.
