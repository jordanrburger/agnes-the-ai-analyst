### Fixed
- **The first answer in a new Copilot conversation no longer stalls for a minute.** When the chat's automatic
  title was saved while the first model call was being dispatched, the save blocked the server until Postgres
  ended the call's routing locks 60 seconds later, and the call then failed and was retried. The title is now
  saved off the server's event loop, a routed call's locks expire after 10 seconds instead of 60, and a lock
  that Postgres already ended is released without failing the call.
