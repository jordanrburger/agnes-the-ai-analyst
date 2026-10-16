### Changed
- **An artifact live-data query that declares no `max_rows` now returns up to
  the instance's `artifacts.limits.max_rows_per_query`, and follows it when an
  admin raises it.** Before, an omitted `max_rows` was written into the stored
  `queries.json` as 5000, so raising the instance limit only helped queries
  that asked for more by name. A declared `max_rows` is still honoured and
  still capped by the instance limit and the 50000 ceiling. Queries published
  before this change keep the 5000 they were stored with (their stored bundle
  and its hash are left untouched, so no approval, code review or cached
  result is invalidated) until they are published again without `max_rows`.
  The artifact-publisher plugin's live-data skill says so (plugin 1.7.2).
