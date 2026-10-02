### Added
- **The GCP Terraform module can run Artifacts without an HMAC key.** Set `artifacts_store_backend = "gcs"`. The module then creates no HMAC key and no Secret Manager secrets, writes `artifacts.object_store.backend: gcs` into `instance.yaml` at boot, and the app reaches the bucket as the VM's own service account. The default stays `s3`.
