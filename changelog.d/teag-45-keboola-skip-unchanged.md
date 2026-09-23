### Changed
- **The scheduled Keboola sync downloads only the tables that changed upstream.**
  Before extracting a due `query_mode='local'` table, the cadence sweep asks
  Storage (one `GET /buckets/{id}/tables` per bucket) and skips the download
  when neither `lastImportDate` nor `lastChangeDate` is newer than the table's
  own `_meta.extracted_at`; skipped tables keep their parquet and views and are
  listed in the job result as `skipped_unchanged`. `/admin/sync` now shows the
  tally of the run it started — refreshed / unchanged-skipped / failed — under
  the toolbar, so a sweep that found nothing new no longer looks identical to
  a tick where nothing was due. A short `sync_schedule`
  (`every 5m`) therefore costs a listing, not a download, so a table is fresh
  within one interval of the flow that loads it instead of the operator guessing
  when the flow finishes. A table is skipped only while its parquet was
  produced by the row's current settings (an extraction-input fingerprint is
  recorded per table and bound to the connection's stack + project, so editing
  `where_filters` or the strategy — or repointing the connection to another
  project — re-extracts even when Storage stood still) and the upstream stamp is older than the
  extraction by a 60 s safety margin. Every doubt (no extract yet, alias
  table, listing failed, last sync errored) resolves to extracting, and `POST /api/sync/trigger`
  with `tables=[...]` always extracts. Switch `keboola_skip_unchanged`
  (`data_source.keboola.skip_unchanged` / `AGNES_KEBOOLA_SKIP_UNCHANGED`, on by
  default) restores the old download-everything behaviour when off.
