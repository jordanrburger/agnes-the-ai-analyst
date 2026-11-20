### Fixed
- **Artifact search switches to pgvector without manual help**: once the vector extension is available on the
  Postgres server, the next search queues the index sweep that converts the section index, even when no artifact is
  stale. Before, the conversion waited until some artifact changed or an admin enqueued `artifacts-index` by hand.
