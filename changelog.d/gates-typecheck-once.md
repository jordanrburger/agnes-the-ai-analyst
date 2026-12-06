### Internal
- The frontend gates no longer regenerate the API types and run the TypeScript
  typecheck in each of their two shards. The `web-static` job of the required
  `test` check runs both on the same commit whenever `web/` or the OpenAPI
  snapshot changed, so the typecheck ran three times per commit and now runs
  once.
