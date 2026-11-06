### Changed
- **A deploy now ends a running chat answer as interrupted instead of pausing it.**
  Durable chat turns (`chat_durable_turns`, *Recover answers after a restart* under
  Chat) are on by default on Postgres-backed instances. Each web chat message is
  recorded with the server that runs it, an answer cut off by a deploy or a lost
  server keeps the part already written and is marked interrupted, and nothing is
  sent again by itself. Stop also works after a reload or a lost connection. An
  instance that already saved this setting keeps its choice; turn it off in
  `/admin/server-config` to keep pausing running answers at a deploy. DuckDB
  instances are unaffected.
