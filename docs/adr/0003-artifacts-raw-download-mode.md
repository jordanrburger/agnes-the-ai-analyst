---
status: accepted
---

# Raw artifact downloads either redirect to the store or stream through Agnes

`GET /p/{share_id}/raw?download=1` used to always answer with a 302 to a
presigned object-store URL. That requires readers' browsers to reach and
trust the store's own endpoint, which holds on public clouds but not for an
internal SeaweedFS or a local-disk backend.

`artifacts.download_mode: redirect | stream` decides it per instance:

- `redirect` (default, unchanged behaviour): a 302 to a presigned URL valid
  for 120 seconds. It keeps large downloads off the app's stream semaphore.
- `stream`: Agnes serves the same bytes itself as an attachment, through the
  existing streaming path and under the same concurrency limit as page views.

The setting is read on every call and is editable in `/admin/server-config`.
The effective mode is policy plus capability: Agnes redirects only when the
setting is `redirect` **and** the active backend can presign. A backend that
cannot presign (local disk, or GCS authenticated as the VM's own identity)
always streams. Being able to sign does not prove that browsers can reach the
store, so an internal S3 store still needs `stream` set explicitly.

## Considered Options

- **A separate public endpoint for presigning.** This would keep redirects
  on-prem, but it still needs a TLS hostname for the store and leaks the
  store's address to readers.
- **Always stream.** This is simplest, but it takes away the offload that
  cloud deployments rely on for large downloads.

## Consequences

- An on-prem instance needs no reader-reachable store endpoint.
- The local end-to-end stack uses `stream`, so `download=1` works there too.
