---
status: accepted
---

# A GCS-native Artifacts backend lets GCP instances drop the HMAC key

On Google Cloud, Artifacts reach their bucket through the S3-compatible
endpoint with a long-lived HMAC key that Terraform mints, parks in Secret
Manager and writes into every VM's `.env`. The VM's own service account
already has `objectAdmin` on that bucket and can get short-lived tokens
automatically (Application Default Credentials). Those tokens cannot sign S3
requests, so using them needs Google's own client.

We add a third backend, `artifacts.object_store.backend: gcs`, built on the
official `google-cloud-storage` library and authenticated through ADC. It
sits behind the same `ObjectStore` interface as `s3` and `local` (ADR 0006).
It cannot presign, so downloads stream through Agnes (ADR 0007), and the VM
needs no new IAM role. The library is a declared dependency, imported only
when the backend is selected.

This is an explicit, approved exception to the rule "S3-compatible only, no
GCS-/AWS-specific client in the core". It follows the on-prem parity rule's
option 2: the portable implementation (`s3`) stays the default and the only
one needed outside Google Cloud, and the GCS backend is chosen by
configuration. Nothing outside the backend module branches on the cloud.

## Considered Options

- **Keep the HMAC key, stored in the vault** (ADR 0008). This is the
  interim state, but it keeps a long-lived secret that has to be rotated and
  can leak.
- **IAM-signed download URLs (`signBlob`).** This keeps the download redirect
  on GCS, but the VM would then need `serviceAccountTokenCreator` on itself,
  which grants more than URL signing, and it would depend on the IAM
  Credentials API. Page views already stream, so this would benefit only
  explicit downloads.
- **A bearer token on boto3 against the S3-compatible endpoint.** Rejected.
  Under OAuth, Google expects `x-goog-*` metadata headers, so Agnes would
  have to translate headers itself.

## Consequences

- The fleet migration runs in order:
  1. Ship the backend.
  2. Canary one instance: reads, uploads, listing, deletion, token refresh
     and downloads across the api and worker roles.
  3. Switch the remaining instances.
  4. Disable the HMAC key reversibly.
  5. Delete the key and its secrets only after the rollback window.

  The Terraform module offers it as `artifacts_store_backend = "gcs"`,
  which creates no HMAC key and no secret. A fleet that has a single
  Artifacts instance may combine steps 2 to 5 in one apply, because the
  bucket is untouched and rolling back is setting `s3` again.
- ADC checks environment and file credentials before the attached service
  account. The store probe reports the identity it actually used.
- The distribution mirror keeps its own S3-only configuration. Enabling
  `gcs` for Artifacts never changes it.
