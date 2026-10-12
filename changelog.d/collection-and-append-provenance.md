### Fixed

- A table uploaded to a Library collection is now registered under its physical table id, so a metric can reference it and its provenance (`sync_state`) is keyed by the registry id; existing collection registrations are repaired by a migration without changing their ids.
- Rows appended to a data-app table now trigger a (debounced) source rebuild on every analytics backend, so the table's last-sync stamp and content hash catch up and verified numbers over it no longer stay `provenance_unknown` until the nightly rebuild.
- Deleting a data-app table that belongs to a data package is refused with `409 table_in_data_packages` (listing the packages the caller can see) instead of silently removing it from those packages.
- Declaring or evolving a data-app table, and refreshing a table profile, now drops the cached `/api/v2/schema` entry, so `agnes schema` reflects the change immediately.
