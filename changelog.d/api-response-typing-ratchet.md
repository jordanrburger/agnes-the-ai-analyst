### Internal
- `tests/snapshots/untyped_api_routes.txt` is a shrink-only ratchet of `/api/`
  routes whose success response has no schema in the OpenAPI snapshot
  (`scripts/list_untyped_api_routes.py`). A typed response is what lets a
  client generate types from `tests/snapshots/openapi.json`, so the list may
  only get shorter: a new untyped route fails the guard, and typing one forces
  the list to be regenerated rather than silently rotting. It backs the
  web-frontend contracts design
  (`docs/superpowers/specs/2026-09-23-web-frontend-contracts-and-react-design.md`).
- The census reads every success (2xx) response that carries JSON, not just the
  first of 200/201. `202 Accepted` is a body like any other, so the accepted
  responses already in the snapshot — job dispatch, collection reingest,
  session cancel — are now tracked instead of escaping the guard, and an
  operation counts as untyped when *any* of its success payloads says nothing.
  Bodyless responses (204, redirects, HTML) declare no `application/json`
  content and so still contribute nothing.
