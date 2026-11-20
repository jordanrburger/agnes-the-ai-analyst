### Fixed
- **Fetching the API schema no longer freezes the server for other users.** The first
  `GET /openapi.json` after a restart built the multi-megabyte schema on the request loop,
  stalling every other request on that process for seconds. The schema is now built once
  per process in a worker thread and served from a cached copy afterwards.
