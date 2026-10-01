### Added
- `GET /api/admin/store/verification-requests` returns the `/admin/store`
  moderation hub's pending organization-verification queue as typed JSON
  (`enabled`, `items`, `total`, `limit`) — the read model the hub's React
  rebuild needs that the public `/api/store/entities` browse endpoint cannot
  give, since its `verification` facet only distinguishes
  `verified`/`unverified`.

### Internal
- Typed the `/api/admin/share-requests` list and decide responses with
  Pydantic `response_model`s (no wire-shape change).
