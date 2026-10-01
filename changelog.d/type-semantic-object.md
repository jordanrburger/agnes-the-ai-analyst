### Internal
- Add `GET /api/semantic-models/{slug}/objects/{object_id}`, a typed read
  endpoint for one object inside a semantic model, backing the
  `/semantic-layer/{slug}/{object_id}` page's upcoming React rewrite with the
  same RBAC tier the page already enforces.
