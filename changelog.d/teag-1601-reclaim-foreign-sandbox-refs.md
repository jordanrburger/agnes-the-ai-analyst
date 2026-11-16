### Fixed
- **New chats start again when the sandbox host is full after a move from Kai to native Docker chat.**
  Making room for a new sandbox now evicts only paused sandboxes of the runtime that counts against
  the limit; the leftover references of migrated Kai conversations no longer use up every attempt,
  which had left new chats failing with "docker_max_total_sandboxes reached".
