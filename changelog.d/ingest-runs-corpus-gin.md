### Internal
- Migration `0229` adds a GIN index on `graph_ingest_runs.corpus_ids`
  (`jsonb_path_ops`), so finding the newest facts-ingest run for a given set
  of collections stays a few milliseconds however long the ingest history
  grows.
