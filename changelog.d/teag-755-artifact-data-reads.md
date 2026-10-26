### Fixed
- **Reading a live-data artifact's stored results is faster.** One request to
  `/api/artifacts/<id>/data`, `/api/artifacts/<id>/data/<name>`, the reader
  host's `/p/<share>/data`, `/p/<share>/data/<name>` and `/p/<share>/numbers`,
  or the home page's pinned values now reads the table registry and the
  version's `queries.json` once, where it read them several times per query. A
  read from the GCS artifact store is now one request instead of two. Responses
  and access checks are unchanged.
