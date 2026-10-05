### Fixed
- **A SharePoint drive change outside a connection's scopes no longer starts a crawl.**
  A change notification covers a whole drive and names no item, so every edit anywhere in the
  drive used to start a full `corpus-extraction` run. Agnes now reads the drive's delta from its
  own cursor and starts a crawl only when the change touches a scope folder; anything it cannot
  rule out (a Graph failure, an ancestry it cannot resolve, a missing cursor, a site scope) still
  starts one. Webhook-triggered crawls of one connection are also spaced at least
  `extraction.webhook_min_interval_s` seconds apart (default 300, editable in `/admin/server-config`;
  a crawl inside the interval is deferred, not dropped), and a webhook no longer pushes back the
  scheduled sweep by resetting `last_run_at`. The `webhook.sharepoint_received` audit row now records
  `subscription_ids`, `resources`, `change_types` and the scope decision.
