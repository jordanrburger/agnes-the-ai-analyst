### Fixed
- **Chat answers that cite documents no longer stall the whole server under load.** Resolving a document link
  ran a slow filename scan on the API's event loop, so websocket, model and MCP traffic queued behind it. The
  lookup now runs on a worker thread with a 2-second budget (past it the answer is sent without links), and a
  new migration adds trigram indexes on `corpus_files` filename and path. On an instance with more than 3
  million file rows the migration skips the build and logs the `CREATE INDEX CONCURRENTLY` statements to run
  once, off-peak.
