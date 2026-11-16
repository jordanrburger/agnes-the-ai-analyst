### Fixed
- **`agnes artifact data` answers for artifacts with large live-data
  snapshots.** Without `--json` it now asks `GET /api/artifacts/{id}/data`
  for `?rows=false`, which returns each query's refresh time, row count and
  verification without the rows, and reads a stored result only for a
  verified-metric or certified-query entry, instead of waiting for every
  snapshot and timing out.
