### Added
- **The GCP Terraform module can run Artifacts without an HMAC key.** Set `artifacts_store_backend = "gcs"`. The module then creates no HMAC key and no Secret Manager secrets, writes `artifacts.object_store.backend: gcs` into `instance.yaml` at boot, and the app reaches the bucket as the VM's own service account. The default stays `s3`.

### Fixed
- **A `backend:` key outside `database:` no longer decides whether the Postgres side-car starts.** The compose-file resolver, the startup script, the database backup and the post-deploy smoke test read only `database.backend` from `instance.yaml`. Before, they took the first `backend:` line in the file, so `artifacts.object_store.backend` sorted ahead of `database:` left the side-car out of the stack.
