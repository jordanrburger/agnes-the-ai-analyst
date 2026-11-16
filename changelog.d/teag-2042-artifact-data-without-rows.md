### Fixed
- **`agnes artifact data` answers for artifacts with large live-data
  snapshots.** Without `--json` it now asks `GET /api/artifacts/{id}/data`
  for `?rows=false`, which returns each query's refresh time, row count and
  verification without reading the stored rows, instead of waiting for every
  snapshot and timing out.
