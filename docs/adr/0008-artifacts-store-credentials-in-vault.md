---
status: accepted
---

# Artifacts' object-store credentials live in the vault, and its settings are live

The S3 key pair used to be read from environment variables named by
`access_key_env` / `secret_key_env`, filled from Terraform's
`runtime_secret_env` on GCP or a plaintext `.env` on-prem. The store client
was built once per process. Rotating a key needed a reboot and a restart, and
an admin could not see or change the store in the UI.

From now on:

- **The key pair is a pair of vault rows**, `artifacts/object_store_access_key`
  and `artifacts/object_store_secret_key`, set through a write-only admin
  endpoint and CLI. The value is never returned and never audited.
- **Endpoint and region are editable in `/admin/server-config`**, and every
  store setting is read on every call. **Bucket, prefix and backend are not
  editable there:** changing them on a populated store strands every stored
  reference, so it is a migration, not a setting.
- **The store client rebuilds when its resolved configuration changes**, so
  rotating a key or moving the endpoint needs no restart. Callers that hold
  the previous client finish with it.
- **Credentials resolve as one pair.** A vault pair with only one row set is
  invalid and never mixed with another source. The active source (`vault`,
  `legacy_env`, `default_chain`, or `invalid`) is reported, never the value.
- **Existing environment sources keep working, frozen.** When a vault row is
  absent, the legacy `*_env` / `AGNES_ARTIFACTS_OBJECT_STORE_*` sources are
  still honoured, so no running instance breaks on upgrade. No new
  environment variable is added. The vault wins when both are present.
- **Store failures stay inside Artifacts.** The startup guard still refuses an
  impossible configuration (no backend target, no Postgres), but bad or
  missing credentials never block boot. A store probe reports them in
  `/api/health/detailed` and in the admin Artifacts report.

## Considered Options

- **Credentials in `instance.yaml`.** It is easy to edit, but it puts a
  secret in a file that is copied, backed up and diffed; the project rule
  forbids it.
- **Drop the environment sources at once.** This is cleaner, but it breaks
  every GCP instance until the fleet re-provisions it.

## Consequences

- The GCP module can stop writing credentials into `.env` once instances
  move to the vault or to keyless access (#3078).
- Rotation is an admin action on a running instance.
