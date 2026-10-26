### Fixed
- **A team channel can be created without data.** The New channel page kept
  **Create channel** disabled, and `POST /api/v1/chat-channels` refused an
  empty `scope`, so an agent that works from instructions and tools rather
  than tables (or an agent and a creator who share no unrestricted data) could
  never be seated in a channel. An empty scope is now accepted on the API, in
  `agnes channel create` (`--scope` is optional) and on the page, which says
  what ticking nothing means; the agent in such a channel uses no table or
  collection.
