### Added
- Artifacts can store blobs in Google Cloud Storage with no access key: set `artifacts.object_store.backend: gcs` and the instance's service account is used through Application Default Credentials. Downloads stream through Agnes in this mode. The default `s3` backend is unchanged.
