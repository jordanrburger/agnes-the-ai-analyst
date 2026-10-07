### Fixed
- **A download whose client has gone no longer keeps the server busy.** uvicorn
  silently drops output after the peer closes, so a `FileResponse` kept reading
  (and gzipping) a multi-gigabyte file to the end for a client that had hung up;
  a new outermost middleware cancels a request on `http.disconnect` once its
  response has started, while a handler that has not yet answered still runs to
  completion.
- **Binary responses are never gzipped.** Compression is now decided by the
  response's content type (text, JSON, XML, SVG and JavaScript only; never
  `text/event-stream`) instead of a hand-kept list of path prefixes, so a
  `knowledge.duckdb` artifact, a parquet, an archive or an image is sent as-is
  on every route. The level drops from 9 to 6.
- **`agnes pull` asks for identity encoding on ranged downloads** and skips a
  knowledge artifact the manifest reports above 2 GiB (`knowledge_skipped` on
  the pull result) instead of attempting it on every session start.

### Added
- **`knowledge.packaging.max_chunks`** (default 300000, editable in
  `/admin/server-config`): a collection with more chunks is not packaged into a
  `knowledge.duckdb` artifact; an existing artifact is withdrawn and the reason
  is recorded in the packaging state, so the manifest stops advertising it.
