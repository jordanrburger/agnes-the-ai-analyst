### Internal
- The required ruff gate now also checks the DTZ rule family (naive datetimes).
  The Keboola connector's export records now carry a UTC timestamp with an
  offset. Values that are naive on purpose carry an explicit `noqa`: a time
  zone's wall-clock probe, test rows that model naive database timestamps,
  and the Keboola table-metadata cache, whose stamp stays in its stored
  format so an image rollback can still read it.
