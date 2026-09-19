### Fixed
- **`/admin/semantic-sources`' "N models" count now opens exactly those
  models.** The link used to land on `/semantic-layer?tab=models` with every
  model the caller could read, which could not distinguish two configured
  sources of the same connector type. A new `source_ref` query param on the
  Models tab narrows the list to one source's own models, RBAC still applied
  underneath, with a removable banner naming the source (#2534).
