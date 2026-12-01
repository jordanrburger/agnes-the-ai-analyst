### Fixed
- Concurrent calls such as `GET /api/me` using the same personal access
  token on Postgres no longer wait for each other's routine last-used
  timestamp updates.
