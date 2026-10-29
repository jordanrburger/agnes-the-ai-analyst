### Fixed
- **Memory checks no longer freeze the whole Agnes process when the database
  pool runs dry.** A check turn read its session's messages and cost, archived
  the session and recorded its attempt with synchronous database calls on the
  event loop, so once worker threads held every pooled connection each of those
  calls stalled chat, the API and health checks for up to the pool timeout (30 s).
  Those calls now run in worker threads, and the app's Postgres pool keeps two
  connections that only the event loop can take, so the remaining synchronous
  calls on the loop never wait behind a queue of threads.
