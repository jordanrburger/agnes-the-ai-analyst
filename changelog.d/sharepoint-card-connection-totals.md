### Fixed
- **The SharePoint source card on `/admin/data-sources` no longer reads one
  run as the connection's state.** The **Indexed** tile was drawn once at page
  load and never refreshed, so a crawl finishing while the page was open left
  it wrong (seen as "Indexed 0" on a connection with 6 indexed documents); it
  now follows the live status poll, which carries a new connection-wide
  `indexed_documents` count on `GET …/extraction/status`. The Runs panel's row
  is now labelled **Latest run** and names the run's kind (crawl, retry of
  failed or empty files, forced reprocess, full re-crawl — a new per-run
  `trigger` field read from the job that ran it), with the connection's own
  indexed total beside it, so a one-file retry's "1 file · 0 new" no longer
  reads as the connection's state. The Facts panel's "Rejected facts (last
  pass)" now shows the newest facts pass over this connection's own
  collections, not the newest pass on the whole instance, which on an
  instance with two SharePoint connections was often the other one's.

### Internal
- Migration `0185` adds a GIN index on `graph_ingest_runs.corpus_ids`
  (`jsonb_path_ops`) so the per-connection "last pass" lookup stays a few
  milliseconds however long the facts-ingest history grows.
