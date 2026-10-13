### Fixed
- **Concurrent env-var updates on a data app could silently drop each other's change.** `PATCH /api/data-apps/{slug}` planned the `env` merge from the row fetched before the per-slug operation lease, so two requests racing on the same app each merged against the same stale snapshot and the later write won outright. `env`/`unset_env` now join `data_identity`/`data_package_ids` under the same lease-then-re-read serialization.
- **The data-app files bucket's `endpoint_url` accepted a link-local or cloud-metadata address.** An admin could point `data_apps.object_store.endpoint_url` at `169.254.169.254` or `metadata.google.internal`, same as the gap the artifacts bucket's endpoint already closes; both now share one refusal check.

### Internal
- Dropped a test that asserted on the Jinja detail page's raw script-file text (no comments in rendered behavior is already covered by the pages that render it); lowered the matching ratchet count.
