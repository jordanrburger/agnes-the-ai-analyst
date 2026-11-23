### Added
- **A meaning search on the artifact list now shows what it did.** Beside **Ranked by meaning**, a line says how
  many vectors the search compared, how fast, and how many top results a second AI model re-read; **How it worked**
  expands the steps. `GET /api/artifacts` carries the numbers as `search_stats`; the vector count covers the whole
  instance, is rounded down to two significant digits and is left out below 100 vectors. Behind the `better_search` switch.
### Fixed
- **Artifact search switches to pgvector without manual help**: once the vector extension is available on the
  Postgres server, the next search queues the index sweep that converts the section index, even when no artifact is
  stale. Before, the conversion waited until some artifact changed or an admin enqueued `artifacts-index` by hand.
