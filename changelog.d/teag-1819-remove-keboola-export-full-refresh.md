### Removed
- **The `Read Keboola Direct extract tables through the Storage API export` setting is gone.** A full refresh of
  a Direct extract (`local`) Keboola table reads through the DuckDB Keboola extension again, with the Storage API
  CSV export as the fallback and for tables with row filters, and a Keboola table registered without a query mode
  stays `local`. The setting was off on every instance; tests showed the export path returns different data than
  the extension for the same table (the `_timestamp` column, timestamps, `NULL` versus empty strings), so it is
  withdrawn rather than rolled out. The warning for a large Direct extract table at registration now always shows.
  A value left in the overlay is ignored and can be cleared.
