### Fixed
- **`agnes snapshot create --estimate` prints `unknown` for a result size the
  server cannot estimate**, instead of `0` rows and `0` bytes. A table served
  from local or materialized data has no result estimate, and `0` read as an
  empty result.
