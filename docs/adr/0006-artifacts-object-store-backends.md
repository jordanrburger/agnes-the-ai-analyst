---
status: accepted
---

# Artifacts store blobs behind one interface with pluggable backends: S3, local disk, GCS

Artifact blobs (built HTML, sources, live-data snapshots, design-system
bundles) live in an object store; their metadata lives in Postgres. The
application reaches the store only through the `ObjectStore` protocol. A
small registry keyed by `artifacts.object_store.backend` (default `s3`)
selects the backend, and each backend brings its own configuration
validation, credential resolution and client construction, with its SDK
imported only when it is selected. A new backend is a new module plus a
registry entry and the shared contract tests; readers, GC and the download
path do not change.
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
  but a deliberate local choice is supported. Every api and worker container
  must mount the same durable volume; a deployment spanning several hosts
  uses `s3`.

## Considered Options

- **Keep S3 only.** This is the simplest code, but every single-host on-prem
  instance then has to run and secure a second service just to hold files.
- **Bundle SeaweedFS as a default compose profile.** It would mean one less
  manual step, but it reverses a recorded decision, and every instance would
  ship and patch a storage server it may not want.
- **A native GCS client.** Approved separately as a third backend (ADR 0010).

## Consequences

- `ObjectStore` gains `last_modified()` and a `can_presign` capability, so
  garbage collection no longer duck-types onto the boto3 client. An unknown
  age still means "keep", and GC reports how many objects it skipped.
- Every backend runs the same contract test suite.
- A backend that cannot presign (local disk) always streams downloads
  (ADR 0007).
- The runbook documents both choices and how to back each one up.
