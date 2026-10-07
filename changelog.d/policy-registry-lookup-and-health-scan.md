### Fixed

- Queries and scans no longer slow down as the table registry grows: resolving a table for access-policy checks reads only table ids and names instead of every registered table's full metadata, once per referenced table.
- `GET /api/health/detailed` no longer stalls every other request while it scans uploaded session files; the scan runs off the request loop.
