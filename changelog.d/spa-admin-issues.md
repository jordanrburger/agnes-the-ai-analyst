### Internal
- Built and tested a React `IndexPage` port of the `/admin/issues` report
  queue (list only — no detail drawer), kept at `spa: false` in
  `web/spa-routes.json` so the Jinja page still serves production. `GET
  /api/admin/issues` now carries a `response_model` (`IssueQueueEnvelope`),
  shrinking the untyped-route ratchet by one.

### Changed
- `GET /api/admin/issues` now also returns `categorizes`, the instance-wide
  answer to whether the Category column applies (the same one the admin
  page renders from). Existing fields are unchanged.
