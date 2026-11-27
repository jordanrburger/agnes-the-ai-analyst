### Internal
- The required ruff gate now also checks the DTZ rule family (naive datetimes).
  Timestamps the Keboola connector writes into its table-metadata cache and
  export records are now in UTC with an offset; a cache entry written before
  this change counts as expired once and is fetched again. Values that are
  naive on purpose (a time zone's wall-clock probe, test rows that model
  naive database timestamps) carry an explicit `noqa`.
