### Added
- Artifacts probes its object store: `/api/health/detailed` (`artifacts_store`) and `GET /api/admin/artifacts/usage` (`store`) now show whether the bucket is reachable, with endpoint, bucket, credential source and last error. A failing store is a warning, never a boot failure. A failure is reported as one of `auth`, `not_found`, `timeout`, `unreachable`, `misconfigured` or `unknown` plus the error type, never the provider's message; the endpoint is shown without any user or password part, the result carries `checked_at`, concurrent requests share one in-flight check, and a store that is not configured reports `credential_source: not_configured`.
- `artifacts.object_store.endpoint_url` in `/admin/server-config` refuses link-local and cloud metadata targets (`169.254.0.0/16`, `fe80::/10`, `fd00:ec2::254`, `metadata.google.internal`) and a URL carrying credentials; internal hosts such as an on-prem `http://seaweedfs:8333` stay allowed.

### Fixed
- `boto3` is declared in the `server` extra instead of reaching the image only through `kbcstorage`; the Artifacts startup guard's install hint now names `agnes[server]`.
