### Fixed
- On Postgres, a group grant added from the Access page without picking a tier was stored with no tier. The admin pages showed it as available, but members never got the data package in their stack, so their queries failed with "not in your stack". Such grants are now backfilled to available, and a new grant always defaults to available, as it already did on DuckDB.
