### Fixed
- Concurrent calls such as `GET /api/me` using the same personal access token
  from the same known IP on Postgres skip busy last-used timestamp updates.
