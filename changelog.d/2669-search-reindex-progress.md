### Changed
- **`agnes admin search-models check` shows the progress of a reindex.** With `better_search` on, it also prints how
  many artifacts the indexer still has to work on for the saved model (counted up to 1000), so an admin can follow the reindex
  after an upgrade or a model change (Postgres app state only). The same `index` object is in `GET /api/admin/search/check`.
