### Fixed
- **Uploading many spreadsheet or CSV files to a collection no longer holds up data refreshes for hours.** Each
  table file used to rebuild the whole analytics database once or twice; files uploaded or re-ingested together
  now share one rebuild of their collection, and a re-ingest no longer rebuilds before re-reading the file. A
  table file shows `processing` until that rebuild has made its table queryable, then `indexed`. The rebuild
  runs as the new `collections-rebuild` job on deployments with a separate worker.
