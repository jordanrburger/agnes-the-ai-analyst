---
status: accepted
---

# Artifacts store blobs in any S3-compatible store, or on local disk for a single host

Artifact blobs (built HTML, sources, live-data snapshots, design-system
bundles) live in an object store; their metadata lives in Postgres. The
application reaches the store only through the `ObjectStore` protocol, and
`S3ObjectStore` (boto3, configurable endpoint) is its default implementation.
Google Cloud Storage is reached through its S3-compatible endpoint and is not
a requirement: on our GCP fleet it is a Terraform choice, not an application
dependency.

Two decisions follow for deployments outside Google Cloud:

- **SeaweedFS is the documented on-prem S3 store, and it is not bundled.** The
  on-prem runbook carries a production compose overlay (pinned image,
  persistent volume, operator-generated keys) that an operator opts into. The
  default compose stack ships no object store. This keeps the three-plane
  scaling design's "no bundled object store" decision; MinIO stays excluded
  for licence reasons.
- **A local-disk backend is an explicit opt-in for single-host instances.**
  `artifacts.object_store.backend: s3 | local` (default `s3`). `local` keeps
  the same key layout as files under the data directory, needs no
  credential, and is backed up with the data disk together with Postgres.
  This amends the earlier "no local-disk fallback by design" rule: there is
  still no silent *fallback* (an unset bucket on `s3` still refuses to boot),
  but a deliberate local choice is supported. A deployment spanning several
  hosts must use `s3` or give every role the same shared filesystem.

## Considered Options

- **Keep S3 only.** This is the simplest code, but every single-host on-prem
  instance then has to run and secure a second service just to hold files.
- **Bundle SeaweedFS as a default compose profile.** It would mean one less
  manual step, but it reverses a recorded decision, and every instance would
  ship and patch a storage server it may not want.
- **A native GCS client.** Out of scope here; it is the keyless-GCP question
  in #3078, which needs separate approval under the on-prem parity rule.

## Consequences

- `ObjectStore` gains `last_modified()`, so garbage collection no longer
  duck-types onto the boto3 client, and both backends answer the same
  contract test suite.
- A local-disk backend cannot presign URLs, so it requires
  `artifacts.download_mode: stream` (ADR 0003).
- The runbook documents both choices and how to back each one up.
