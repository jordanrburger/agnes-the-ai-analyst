### Removed
- **The `Read Keboola Direct extract tables through the Storage API export` setting is gone.** A full refresh of
  a Direct extract (`local`) Keboola table reads through the DuckDB Keboola extension, with the Storage API CSV
  export as the fallback and for tables with row filters, and a Keboola table registered without a query mode
  stays `local`, as on every instance that had the setting off. Tests showed the export path returns different
  data than the extension and its CSV fallback for the same table (the `_timestamp` column, timestamps, `NULL`
  versus empty strings), so it is withdrawn rather than rolled out. The large-table warning for an unfiltered
  Direct extract full refresh keeps its threshold (`0` turns it off). A value left in the overlay is ignored and
  can be cleared.
- **BREAKING** (only for an instance that had the setting on): a Keboola registration that omits the query mode
  is `local` again, so a call that passes a nonblank `source_query` must now send `query_mode: materialized`
  explicitly. A Direct extract table on `on_change` that the export last synced can keep that data while
  scheduled syncs find it unchanged in Keboola; sync it by name to rebuild it through the extension path.
