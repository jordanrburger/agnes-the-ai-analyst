### Fixed
- **Fetching the API schema stalls other requests far less.** The first `GET /openapi.json`
  after a restart built and serialized the multi-megabyte schema on the request loop, holding
  up every other request on that process for seconds, and each later call re-serialized it.
  The schema is now built once per process in a worker thread and later calls reuse the
  rendered response.
