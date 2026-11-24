### Changed
- **`agnes admin search-models check` shows the progress of an artifact reindex.** With `better_search` on and a
  Postgres app state, the `index` part also prints how many artifacts the indexer still has to work on for the saved
  model (counted up to 1000), so an admin can follow the reindex after an upgrade or a model change. The same
  `artifacts_to_index` is in `GET /api/admin/search/check`.
