### Added
- **A data app's Deployments tab can open a deployment's details** (state, approval, commit, trigger, timing, its captured deploy-check findings and log tail) instead of only the list — the data was already served by `GET /api/data-apps/{slug}/deployments/{id}`.
- **The Files tab's upload can target a path, not just the picked file's own name**, so a nested path (`img/logo.png`) can be uploaded or replaced from the page; the API already accepted an arbitrary path.

### Fixed
- **Concurrent env-var updates on a data app could silently drop each other's change.** `PATCH /api/data-apps/{slug}` planned the `env` merge from the row fetched before the per-slug operation lease, so two requests racing on the same app each merged against the same stale snapshot and the later write won outright. `env`/`unset_env` now join `data_identity`/`data_package_ids` under the same lease-then-re-read serialization.
- **The data-app files bucket's `endpoint_url` accepted a link-local or cloud-metadata address.** An admin could point `data_apps.object_store.endpoint_url` at `169.254.169.254` or `metadata.google.internal`, same as the gap the artifacts bucket's endpoint already closes; both now share one refusal check.
- **Changing the data-app files bucket/prefix/endpoint/region while any app has files stored would strand those files in the old location.** `/admin/server-config` now refuses such a `data_apps.object_store.*` change with `409` while any data app has files, naming the fix (delete or export the files first).
- **Uploading or deleting a data-app file held a pooled Postgres connection for the whole object-store network call**, so enough concurrent file operations could exhaust the connection pool. The per-path lock that serializes an upload against a delete on the same path now uses the coordination backend's lease (Redis in a multi-replica deployment, in-process in a single-replica one) instead of a session-level Postgres advisory lock, so no DB connection is held across the object-store I/O.

### Internal
- Dropped a test that asserted on the Jinja detail page's raw script-file text (no comments in rendered behavior is already covered by the pages that render it); lowered the matching ratchet count.
