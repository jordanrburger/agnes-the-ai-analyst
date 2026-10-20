### Fixed
- A live-data query that overlapped a sync rebuild is no longer marked "unverified (provenance_unknown)" when the table's data did not change; it stays verified with the as-of time read before the query.
