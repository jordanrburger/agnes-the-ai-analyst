### Fixed

- A table uploaded to a Library collection is now registered under its physical table id, so a metric can reference it and its provenance (`sync_state`) is keyed by the registry id; existing collection registrations are repaired by a migration without changing their ids.
- Rows appended to a data-app table now refresh that source's provenance (last-sync stamp and content hash, debounced; other sources are untouched on the legacy backend, a source rebuild on DuckLake) and verified numbers over it no longer stay `provenance_unknown` until the nightly rebuild.
- Deleting a data-app table that belongs to a data package is refused with `409 table_in_data_packages` (listing the active packages the caller can see) instead of silently removing it from those packages.
- Declaring or evolving a data-app table, and refreshing a table profile, now drops the cached `/api/v2/schema` entry, so `agnes schema` reflects the change immediately.
- The catalog (agnes catalog, GET /api/v2/catalog, the table detail page) now carries a display_name for Library collection tables, so analysts keep seeing the uploaded file name while the registry id is used for querying.
