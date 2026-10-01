### Internal
- `POST /api/marketplaces/{id}/sync` now declares a `response_model`
  (`MarketplaceSyncResponse`), so the SPA client generates a typed response
  instead of an untyped fetch. The serialized payload is unchanged.
