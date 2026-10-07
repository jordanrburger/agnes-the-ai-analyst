### Fixed
- Keboola metadata pushes and Storage API calls encode table, column, bucket, job, and file identifiers as URL path segments, and refuse identifiers that could address another endpoint (`/`, `?`, `#`, `%`, `\`, `.` or `..`).
