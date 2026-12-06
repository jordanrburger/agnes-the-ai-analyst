### Internal
- The frontend gates regenerate the API types and run the TypeScript
  typecheck only on a manual dispatch, in one shard. On a pull request, in
  the merge queue and on `main` the `web-static` job of the required `test`
  check runs both whenever `web/` or an API snapshot changed, so the
  typecheck ran three times per commit and now runs once.
