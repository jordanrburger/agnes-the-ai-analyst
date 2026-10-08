### Internal
- Add `GET /api/semantic-models/{slug}/overview`, a typed read endpoint for one
  semantic model's browse view (provenance, sync state, per-type counts and the
  filtered object list of a tab), backing the `/semantic-layer/{slug}` page's
  upcoming React rewrite with the same RBAC tier the page already enforces.
