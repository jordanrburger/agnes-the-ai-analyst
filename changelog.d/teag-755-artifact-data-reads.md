### Fixed
- **Live-data artifacts load their stored results faster.** Reading a stored
  result, through `/api/artifacts/<id>/data`, `/api/artifacts/<id>/data/<name>`,
  the reader host's `/p/<share>/data`, `/p/<share>/data/<name>` and
  `/p/<share>/numbers`, or the home page's pinned values, now looks up the
  instance's tables and the artifact's saved queries once per request instead of
  several times per query, and a read from the GCS artifact store is one request
  instead of two. Responses and access checks are unchanged.
