### Fixed
- A Keboola `remote` (live) table registered against a named connection now
  becomes queryable: the scheduled sync sweep now refreshes `remote` rows,
  not just `local` ones, and a new registration rebuilds the connection's
  view synchronously. Each connection gets its own `_remote_attach` alias
  and credential, instead of sharing (and sometimes losing) the instance's
  global one.
