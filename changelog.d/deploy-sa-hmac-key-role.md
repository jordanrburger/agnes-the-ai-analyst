### Fixed

- `scripts/bootstrap-gcp.sh` now grants the Terraform deploy service account `roles/storage.hmacKeyAdmin`. Enabling Artifacts (`artifacts_enabled = true`) creates an HMAC key, which `roles/storage.admin` does not permit, so the first apply failed with `403 ... storage.hmacKeys.create`. A deploy account bootstrapped earlier needs the role granted once by hand; the Artifacts enabling guide shows the command.
