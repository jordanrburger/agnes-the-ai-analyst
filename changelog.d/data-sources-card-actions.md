### Added

- The new Data sources page's source details now carry every per-source control of the classic page: rename, test connection, rotate or set the storage token, set or remove the semantic-layer token, clear the bound project, make a Keboola project the default, change BigQuery enforcement (with the widen confirmation), turn chat tools on or off and grant them to groups, delete a source, and import a Keboola source configured in instance settings as a managed connection. Pipeline facts link to the pages behind them, and a token/project mismatch is flagged on the source.

### Internal

- `GET /api/admin/semantic-layer/coverage` declares its response model, and the data-sources overview card says when a derived Keboola source can be imported.
