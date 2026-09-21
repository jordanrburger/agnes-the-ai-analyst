### Fixed
- **A chat message that never reached the server no longer vanishes with no
  trace.** A dropped or reconnecting WebSocket, a reconnect that ran out of
  retries, or a server-side error between receiving a message and saving it
  used to silently erase the submit — no error, no draft kept, and no
  persisted row. The text now comes back to the composer with a note saying
  it needs to be sent again, and a server-side send failure answers on the
  same connection instead of closing it outright.
