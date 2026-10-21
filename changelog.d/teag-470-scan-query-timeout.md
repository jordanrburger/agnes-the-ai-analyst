### Fixed
- **`agnes snapshot create` and other remote-table scans now wait as long as
  `AGNES_QUERY_TIMEOUT` says.** The scan, the multipart uploads and the stream
  downloads in the CLI's v2 client stopped after a fixed 600 seconds whatever
  the variable was set to; unset, they still wait 600 seconds. The read-timeout
  hint now suggests a value above the wait that just ran out (it used to
  suggest 600, the value already in use) and says that a BigQuery job the
  server runs through `bigquery_query()` is also cut off at the BigQuery
  query timeout (`data_source.bigquery.query_timeout_ms`), which an admin can
  raise in Instance settings.
