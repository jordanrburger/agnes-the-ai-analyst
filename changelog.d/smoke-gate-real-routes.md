### Fixed
- **The release smoke gate now checks the catalog and marketplace routes that exist.**
  `scripts/smoke-test.sh` and `scripts/ops/post-deploy-smoke-test.sh` requested
  `GET /api/catalog` and `GET /api/marketplace.zip`, which no route serves, and accepted
  the 404 the web catch-all answers, so those checks could not fail on a removed or renamed
  route and the post-merge auto-rollback could not react to one. They now request
  `GET /api/catalog/tables` and `GET /marketplace.zip` and pass only on 200, and the
  metrics check no longer accepts 404 either. The database probe at the top of the smoke
  test posted to `/auth/email/request`, which does not exist, so it never reached the
  database; it now uses `/auth/email/send-link`, passes only on 200, fails on anything else
  (a 405 means the route is gone), and reports SKIP instead of a pass it did not earn when
  the magic-link sign-in is not offered on the instance.

### Internal
- `tests/test_smoke_scripts_hit_real_routes.py` resolves every URL both smoke scripts
  request against the real app's routes, rejects a status set that accepts 404, and runs
  the probe's verdict block for each status; the post-deploy shell harness gained scenarios
  for both routes.
