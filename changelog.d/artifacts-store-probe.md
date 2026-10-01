### Added
- Artifacts probes its object store: `/api/health/detailed` (`artifacts_store`) and `GET /api/admin/artifacts/usage` (`store`) now show whether the bucket is reachable, with endpoint, bucket, credential source and last error. A failing store is a warning, never a boot failure.

### Fixed
- `boto3` is declared in the `server` extra instead of reaching the image only through `kbcstorage`; the Artifacts startup guard's install hint now names `agnes[server]`.
