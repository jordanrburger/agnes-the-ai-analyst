### Fixed
- **`POST /api/mcp/query-table/{table_id}` now sets `truncated` only when rows were left out.**
  The flag used to say whether the requested `limit` exceeded the 1000-row cap, so a full answer
  could read `truncated: true` and a cut one `truncated: false`; it now means that more rows matched
  than were returned, the same as `POST /api/query`.
