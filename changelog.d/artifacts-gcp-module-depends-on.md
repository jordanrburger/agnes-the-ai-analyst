### Fixed
- **The GCP module no longer boots an Artifacts VM before its object-store secrets and bucket grant exist.** The VM now waits for the two artifact secret versions and the bucket IAM member, so a `-replace` cannot write empty keys into `.env`.

### Added
- `artifacts_keep_bucket` module variable keeps the Artifacts bucket when `artifacts_enabled` is turned off, so disabling the feature no longer risks the stored artifacts.
