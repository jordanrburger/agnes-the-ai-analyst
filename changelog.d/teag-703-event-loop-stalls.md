### Fixed
- **A long documentation search no longer stalls the whole instance.** `GET /api/documentation`
  (and through it the MCP tool `documentation_search` and `agnes docs list TERM`) refuses a `q`
  longer than 2,000 characters with 422, as the knowledge and collection searches do, counts each
  repeated word once, and runs off the event loop. A 1,000-word query used to block every request
  for seconds.
- **A very large SQL statement or a one-million-row answer delays other requests less.**
  `POST /api/query` checks a statement's text once per request where it used to parse the same
  text up to four times, builds the JSON answer off the event loop, and reads large results in
  batches. The server also stops re-scanning the objects it loaded at startup on every full
  garbage collection, which removes most of the pauses that a large request caused for everyone
  else.
