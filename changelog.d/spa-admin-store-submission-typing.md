### Added
- `GET /api/admin/store/submissions/{submission_id}/detail` returns the
  `/admin/store/submissions/{id}` detail page's full read model as typed
  JSON — entity lifecycle, delete scope, sibling versions, override
  attribution and activity timeline — for the page's React rebuild.

### Internal
- Typed the `GET`/`POST` `/api/admin/store/submissions/{submission_id}`
  (detail, override, rescan, retry) responses with Pydantic
  `response_model`s (no wire-shape change).
